# -*- coding: utf-8 -*-
"""astrbot_plugin_forward_reader — 合并转发读取工具（作者 BYGLY）

仅供 LLM 调用的插件，不注册任何聊天指令，也不会主动发送消息。

当用户要求查看、总结或转述某条 QQ 合并转发的聊天记录时，模型可以调用：

  - read_forwarded_chat
      读取当前消息/引用里附带的转发记录；如果没有，则读取最近一条转发。
  - read_forwarded_chat_by_index
      按序号读取最近缓存中的转发记录（0 = 最近一条）。
  - search_forwarded_chat
      按关键词在最近的转发记录里查找包含该关键词的一条记录。
  - search_group_forwards
      回查群历史消息中的合并转发，按天数、发送者、关键词筛选并展开。

实现原理：
- AstrBot 收到合并转发时只有一个 Forward(id) 组件，正文需要调用
  OneBot V11 的 get_forward_msg 获取；
- 插件用一个不回复的消息监听器缓存最近转发的 id；
- 历史记录通过 get_group_msg_history 找到转发卡片后逐个展开；
- 嵌套转发递归读取（有层数/循环/次数保护），图片以 ImageContent 返回给模型；
- LLM 工具按需返回文本和图片，不主动发送聊天消息。

作者：BYGLY
版本：2.3.1
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import mimetypes
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
from mcp.types import CallToolResult, ImageContent, TextContent

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import (
    At,
    Face,
    File,
    Forward,
    Image,
    Json,
    Node,
    Nodes,
    Plain,
    Record,
    Reply,
    Video,
)
from astrbot.api.star import Context, Star

PLUGIN_NAME = "astrbot_plugin_forward_reader"
PLUGIN_VERSION = "2.3.1"

DEFAULT_TITLE_TEMPLATE = "合并转发内容（共 {total} 条）"
DEFAULT_TRUNCATED_TEXT = "… 共 {total} 条，仅显示前 {shown} 条"
DEFAULT_EMPTY_MESSAGE_TEXT = "（空消息）"
DEFAULT_NO_RECORD_REPLY = "当前上下文没有可读取的合并转发记录。"
DEFAULT_NO_CONTENT_REPLY = "该转发记录中没有可显示的文本内容。"
DEFAULT_ERROR_REPLY = "读取合并转发失败：{error}"

_AT_PATTERN = re.compile(r"@[^\s()]*\(\d+\)")


def as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,，;；\n\r]+", value) if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


def fill_placeholders(template: str, values: dict[str, Any]) -> str:
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(values[key]) if key in values else match.group(0)

    return re.sub(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", _replace, template)


class ForwardReadError(Exception):
    """读取合并转发失败。"""


@dataclass
class ImageAttachment:
    url: str = ""
    path: str = ""
    base64: str = ""
    mime: str = ""


@dataclass
class ForwardMessage:
    sender: str
    text: str
    time: int = 0
    depth: int = 0
    images: list[ImageAttachment] = field(default_factory=list)


class ForwardReader(Star):
    """合并转发读取工具主类。"""

    def __init__(self, context: Context, config: dict | None = None) -> None:
        super().__init__(context)
        self.config = config or {}
        # scope -> [(forward_id, cached_at), ...]，最近的在最前面
        self._recent: dict[str, list[tuple[str, float]]] = {}

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _conf(self, key: str, default: Any = None) -> Any:
        try:
            return self.config.get(key, default)
        except Exception:
            return default

    def _conf_str(self, key: str, default: str = "") -> str:
        value = self._conf(key, default)
        return default if value is None else str(value)

    def _conf_bool(self, key: str, default: bool = False) -> bool:
        value = self._conf(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on", "是", "开", "启用"}
        return bool(value)

    def _conf_int(self, key: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self._conf(key, default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def _conf_list(self, key: str, default: list[str] | None = None) -> list[str]:
        return as_list(self._conf(key, default or []))

    # ------------------------------------------------------------------
    # 事件基础信息
    # ------------------------------------------------------------------
    @staticmethod
    def _group_id(event: AstrMessageEvent) -> str:
        try:
            return str(event.get_group_id() or "").strip()
        except Exception:
            return ""

    def _scope(self, event: AstrMessageEvent) -> str:
        try:
            platform = str(event.get_platform_name() or "")
        except Exception:
            platform = ""
        group_id = self._group_id(event)
        if group_id:
            return f"{platform}:group:{group_id}"
        try:
            session_id = str(event.get_session_id() or "")
        except Exception:
            session_id = str(event.get_sender_id() or "")
        return f"{platform}:private:{session_id}"

    def _allowed(self, event: AstrMessageEvent) -> bool:
        group_id = self._group_id(event)
        if group_id:
            whitelist = self._conf_list("group_whitelist")
            if whitelist and "*" not in whitelist and group_id not in whitelist:
                return False
            if group_id in self._conf_list("group_blacklist"):
                return False
        elif not self._conf_bool("private_enable", True):
            return False
        try:
            user_id = str(event.get_sender_id() or "")
        except Exception:
            user_id = ""
        return not (user_id and user_id in self._conf_list("user_blacklist"))

    @staticmethod
    def _is_self_event(event: AstrMessageEvent) -> bool:
        try:
            sender = str(event.get_sender_id() or "")
            self_id = str(event.get_self_id() or "")
            return bool(self_id) and sender == self_id
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 最近转发缓存
    # ------------------------------------------------------------------
    def _remember_forward(self, scope: str, forward_id: str) -> None:
        if not forward_id:
            return
        now = time.time()
        entries = [
            item for item in self._recent.get(scope, []) if item[0] != forward_id
        ]
        entries.insert(0, (forward_id, now))
        limit = self._conf_int("max_cached_forwards", 5, 1, 20)
        self._recent[scope] = entries[:limit]

    def _recent_ids(self, scope: str) -> list[str]:
        entries = self._recent.get(scope, [])
        ttl = self._conf_int("cache_ttl_seconds", 1800, 30, 86400)
        now = time.time()
        fresh = [item for item in entries if now - item[1] <= ttl]
        self._recent[scope] = fresh
        return [item[0] for item in fresh]

    def _find_targets(
        self, event: AstrMessageEvent
    ) -> tuple[list[str], list[Node | Nodes]]:
        forward_ids: list[str] = []
        inline_nodes: list[Node | Nodes] = []

        def walk(components: list[Any] | None, depth: int = 0) -> None:
            if depth > 3 or not components:
                return
            for component in components:
                if isinstance(component, Forward) and component.id:
                    value = str(component.id)
                    if value not in forward_ids:
                        forward_ids.append(value)
                elif isinstance(component, Nodes):
                    inline_nodes.append(component)
                elif isinstance(component, Node):
                    inline_nodes.append(component)
                elif isinstance(component, Reply) and component.chain:
                    walk(component.chain, depth + 1)

        try:
            walk(event.get_messages() or [])
        except Exception:
            pass
        return forward_ids, inline_nodes

    # ------------------------------------------------------------------
    # OneBot 读取与解析
    # ------------------------------------------------------------------
    def _get_client(self, event: AstrMessageEvent) -> Any:
        try:
            if event.get_platform_name() != "aiocqhttp":
                return None
        except Exception:
            return None
        try:
            platform_id = event.get_platform_id()
        except Exception:
            platform_id = ""
        context = getattr(self, "context", None)
        if context is not None and platform_id:
            try:
                platform = context.get_platform_inst(platform_id)
                if platform is not None:
                    client = platform.get_client()
                    if client is not None:
                        return client
            except Exception:
                pass
        return getattr(event, "bot", None)

    def _max_depth(self) -> int:
        return self._conf_int("max_nested_depth", 50, 1, 200)

    def _max_fetches(self) -> int:
        return self._conf_int("max_nested_fetches", 100, 1, 500)

    @staticmethod
    def _marker(text: str, depth: int) -> ForwardMessage:
        return ForwardMessage(sender="", text=text, time=0, depth=depth)

    @staticmethod
    def _usable_nested(messages: list[ForwardMessage]) -> bool:
        if not messages:
            return False
        markers = {
            "[嵌套转发读取失败]",
            "[循环转发，已停止]",
            "[嵌套层数超过上限]",
            "[嵌套转发过多，已停止]",
        }
        return not (
            len(messages) == 1
            and not messages[0].sender
            and messages[0].text in markers
        )

    @staticmethod
    def _image_attachment(data: dict[str, Any]) -> ImageAttachment | None:
        url = str(data.get("url") or data.get("imageUrl") or "").strip()
        if url.startswith(("http://", "https://")):
            return ImageAttachment(url=url)
        for key in ("path", "file"):
            value = str(data.get(key) or "").strip()
            if value.startswith(("http://", "https://")):
                return ImageAttachment(url=value)
            if value.startswith("base64://"):
                return ImageAttachment(base64=value[9:])
            if value and Path(value).is_file():
                return ImageAttachment(path=value)
        for key in ("base64", "file_base64", "fileBase64"):
            value = str(data.get(key) or "").strip()
            if value:
                if value.startswith("base64://"):
                    value = value[9:]
                return ImageAttachment(base64=value)
        return None

    @staticmethod
    def _component_image(component: Any) -> ImageAttachment | None:
        for key in ("url", "file", "path"):
            value = str(getattr(component, key, "") or "").strip()
            if value.startswith(("http://", "https://")):
                return ImageAttachment(url=value)
            if value and Path(value).is_file():
                return ImageAttachment(path=value)
        return None

    @staticmethod
    def _guess_image_mime(data: bytes, fallback: str = "") -> str:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith(b"GIF8"):
            return "image/gif"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "image/webp"
        if data.startswith(b"\xff\xd8"):
            return "image/jpeg"
        return fallback or "image/jpeg"

    async def _load_image(self, attachment: ImageAttachment) -> tuple[str, str] | None:
        max_bytes = self._conf_int("image_max_bytes", 5_000_000, 100_000, 20_000_000)
        mime = attachment.mime or ""
        data: bytes | None = None
        if attachment.base64:
            try:
                data = base64.b64decode(attachment.base64, validate=False)
            except Exception:
                data = None
        elif attachment.path:
            try:
                if Path(attachment.path).stat().st_size > max_bytes:
                    return None
                data = Path(attachment.path).read_bytes()
            except Exception:
                data = None
        elif attachment.url:
            timeout = self._conf_int("forward_timeout_seconds", 10, 1, 60)
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=timeout)
                ) as session:
                    async with session.get(
                        attachment.url,
                        headers={"User-Agent": "Mozilla/5.0 AstrBot"},
                    ) as response:
                        if response.status != 200:
                            return None
                        parts: list[bytes] = []
                        total = 0
                        async for chunk in response.content.iter_chunked(65536):
                            total += len(chunk)
                            if total > max_bytes:
                                return None
                            parts.append(chunk)
                        data = b"".join(parts)
                        if not mime:
                            mime = response.headers.get("Content-Type", "").split(";")[0]
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"[合并转发读取] 图片下载失败: {exc}")
                data = None
        if not data:
            return None
        if not mime:
            if attachment.path:
                mime = mimetypes.guess_type(attachment.path)[0] or ""
            mime = self._guess_image_mime(data, mime)
        return base64.b64encode(data).decode("ascii"), mime

    async def _tool_result(self, messages: list[ForwardMessage]) -> Any:
        return await self._build_tool_result(self._format_result(messages), messages)

    async def _build_tool_result(
        self, text: str, messages: list[ForwardMessage]
    ) -> Any:
        max_images = self._conf_int("tool_max_images", 4, 0, 20)
        if max_images <= 0:
            return text
        attachments: list[ImageAttachment] = []
        seen: set[str] = set()
        max_messages = self._conf_int("tool_max_messages", 50, 1, 200)
        for message in messages[:max_messages]:
            for attachment in message.images:
                key = attachment.url or attachment.path or attachment.base64[:80]
                if key in seen:
                    continue
                seen.add(key)
                attachments.append(attachment)
                if len(attachments) >= max_images:
                    break
            if len(attachments) >= max_images:
                break
        if not attachments:
            return text
        contents: list[Any] = [TextContent(type="text", text=text)]
        for attachment in attachments:
            loaded = await self._load_image(attachment)
            if not loaded:
                continue
            data, mime = loaded
            contents.append(
                ImageContent(type="image", data=data, mimeType=mime)
            )
        if len(contents) == 1:
            return text
        return CallToolResult(content=contents)

    async def _fetch_forward(
        self,
        event: AstrMessageEvent,
        forward_id: str,
        depth: int = 0,
        seen: set[str] | None = None,
        state: dict[str, int] | None = None,
        top_level: bool = True,
    ) -> list[ForwardMessage]:
        if not forward_id:
            return []
        if depth > self._max_depth():
            return [self._marker("[嵌套层数超过上限]", depth)]
        if forward_id in (seen or set()):
            return [self._marker("[循环转发，已停止]", depth)]
        if state is None:
            state = {"fetches": 0}
        if state["fetches"] >= self._max_fetches():
            return [self._marker("[嵌套转发过多，已停止]", depth)]
        state["fetches"] += 1
        next_seen = set(seen or set())
        next_seen.add(forward_id)

        client = self._get_client(event)
        if client is None:
            if top_level:
                raise ForwardReadError("当前平台不支持 get_forward_msg")
            return [self._marker("[嵌套转发读取失败]", depth)]
        timeout = self._conf_int("forward_timeout_seconds", 10, 1, 60)
        last_error: Exception | None = None
        for kwargs in ({"id": forward_id}, {"message_id": forward_id}):
            try:
                raw = await asyncio.wait_for(
                    client.call_action("get_forward_msg", **kwargs), timeout=timeout
                )
                return await self._parse_payload(
                    raw, event, depth, next_seen, state
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
        if top_level:
            raise ForwardReadError(str(last_error) if last_error else "读取失败")
        logger.debug(f"[合并转发读取] 嵌套转发 {forward_id} 读取失败: {last_error}")
        return [self._marker("[嵌套转发读取失败]", depth)]

    async def _parse_payload(
        self,
        raw: Any,
        event: AstrMessageEvent,
        depth: int,
        seen: set[str],
        state: dict[str, int],
    ) -> list[ForwardMessage]:
        entries: list[Any] = []
        if isinstance(raw, list):
            entries = raw
        elif isinstance(raw, dict):
            messages = raw.get("messages")
            if isinstance(messages, list):
                entries = messages
            elif isinstance(messages, dict):
                nested = messages.get("messages")
                if isinstance(nested, list):
                    entries = nested
            elif isinstance(raw.get("data"), list):
                entries = raw["data"]
            elif isinstance(raw.get("data"), dict):
                nested = raw["data"].get("messages")
                if isinstance(nested, list):
                    entries = nested
        if not entries:
            return []

        result: list[ForwardMessage] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            payload = entry
            if (
                str(entry.get("type") or "") == "node"
                and isinstance(entry.get("data"), dict)
            ):
                payload = entry["data"]

            sender = payload.get("sender")
            sender = sender if isinstance(sender, dict) else {}
            name = str(
                sender.get("card")
                or sender.get("nickname")
                or sender.get("name")
                or payload.get("name")
                or sender.get("user_id")
                or ""
            ).strip()

            content = (
                payload.get("content")
                if "content" in payload
                else payload.get("message")
            )
            if content is None:
                content = payload.get("raw_message")

            nested: list[ForwardMessage] = []
            images: list[ImageAttachment] = []
            if isinstance(content, str):
                text = content.strip()
            elif isinstance(content, list):
                text, nested, images = await self._onebot_segments(
                    content, event, depth, seen, state
                )
            else:
                text = ""

            if not text and isinstance(payload.get("raw_message"), str):
                text = str(payload["raw_message"]).strip()
            try:
                timestamp = int(payload.get("time") or 0)
            except (TypeError, ValueError):
                timestamp = 0

            if text or name or images:
                result.append(
                    ForwardMessage(
                        sender=name,
                        text=text,
                        time=timestamp,
                        depth=depth,
                        images=images,
                    )
                )
            elif nested:
                result.append(self._marker("[嵌套转发]", depth))
            result.extend(nested)
        return result

    def _extract_json_forward_id(self, data: dict[str, Any]) -> str:
        raw = data.get("data") if "data" in data else data
        payload: Any = None
        if isinstance(raw, str):
            try:
                payload = json.loads(raw)
            except Exception:
                return ""
        elif isinstance(raw, dict):
            payload = raw
        if not isinstance(payload, dict):
            return ""
        text = json.dumps(payload, ensure_ascii=False)
        if not any(
            hint in text
            for hint in ("multimsg", "聊天记录", "forward", "resid", "resId")
        ):
            return ""
        found: list[str] = []

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    key_text = str(key).lower()
                    if key_text in {"resid", "forward_id", "forwardid"} and isinstance(
                        item, str
                    ):
                        if item.strip():
                            found.append(item.strip())
                    elif (
                        key_text == "id"
                        and isinstance(item, str)
                        and item.strip()
                        and ("multimsg" in text or "resid" in text)
                    ):
                        found.append(item.strip())
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(payload)
        return found[0] if found else ""

    async def _onebot_xml_content(
        self,
        data: dict[str, Any],
        event: AstrMessageEvent,
        depth: int,
        seen: set[str],
        state: dict[str, int],
    ) -> tuple[str, list[ForwardMessage]]:
        xml_text = data.get("data") or data.get("xml") or ""
        if not isinstance(xml_text, str) or not xml_text.strip():
            return "", []
        resid_match = re.search(r'm_resid="([^"]*)"', xml_text)
        resid = resid_match.group(1).strip() if resid_match else ""
        if resid:
            nested = await self._fetch_forward(
                event, resid, depth + 1, seen, state, top_level=False
            )
            if self._usable_nested(nested):
                return "", nested

        titles = [
            html.unescape(match).strip()
            for match in re.findall(r"<title[^>]*>(.*?)</title>", xml_text, re.S)
        ]
        summary = re.findall(r"<summary[^>]*>(.*?)</summary>", xml_text, re.S)
        summary_text = html.unescape(summary[0]).strip() if summary else ""
        preview_parts: list[str] = []
        for item in titles + ([summary_text] if summary_text else []):
            if item and item not in preview_parts:
                preview_parts.append(item)
        if preview_parts:
            return f"[嵌套转发] {' / '.join(preview_parts)}", []
        if resid:
            return "[嵌套转发]（内容读取失败）", []
        if re.search(r'm_fileName="[^"]+"', xml_text):
            return "[嵌套转发]（缺少 resid，只能看到预览）", []
        return "[嵌套转发]", []

    async def _onebot_segments(
        self,
        content: list[Any],
        event: AstrMessageEvent,
        depth: int,
        seen: set[str],
        state: dict[str, int],
    ) -> tuple[str, list[ForwardMessage], list[ImageAttachment]]:
        parts: list[str] = []
        nested: list[ForwardMessage] = []
        images: list[ImageAttachment] = []
        for segment in content:
            if not isinstance(segment, dict):
                continue
            seg_type = str(segment.get("type") or "")
            data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
            if seg_type == "text":
                parts.append(str(data.get("text") or ""))
            elif seg_type == "at":
                name = data.get("name") or data.get("qq") or ""
                if name:
                    parts.append(f"@{name} ")
            elif seg_type == "image":
                attachment = self._image_attachment(data)
                if attachment is not None:
                    images.append(attachment)
                parts.append("[图片]")
            elif seg_type == "face":
                parts.append("[表情]")
            elif seg_type == "record":
                parts.append("[语音]")
            elif seg_type == "video":
                parts.append("[视频]")
            elif seg_type == "file":
                parts.append("[文件]")
            elif seg_type == "json":
                forward_id = self._extract_json_forward_id(data)
                if forward_id:
                    nested.extend(
                        await self._fetch_forward(
                            event,
                            forward_id,
                            depth + 1,
                            seen,
                            state,
                            top_level=False,
                        )
                    )
                else:
                    parts.append("[卡片]")
            elif seg_type in {"xml", "xmlmsg"}:
                text, nested_xml = await self._onebot_xml_content(
                    data, event, depth, seen, state
                )
                if text:
                    parts.append(text)
                nested.extend(nested_xml)
            elif seg_type in {"forward", "forward_msg"}:
                forward_id = data.get("id") or data.get("message_id")
                has_inline = (
                    isinstance(data.get("content"), (list, dict))
                    or isinstance(data.get("messages"), (list, dict))
                    or isinstance(data.get("message"), (list, dict))
                )
                if forward_id:
                    fetched = await self._fetch_forward(
                        event,
                        str(forward_id),
                        depth + 1,
                        seen,
                        state,
                        top_level=False,
                    )
                    if self._usable_nested(fetched) or not has_inline:
                        nested.extend(fetched)
                    else:
                        nested.extend(
                            await self._parse_inline_node_data(
                                data, event, depth + 1, seen, state
                            )
                        )
                elif has_inline:
                    # 部分 OneBot 实现会把嵌套转发的 node 列表直接放在
                    # forward 段的 content/messages 里，没有独立 id
                    nested.extend(
                        await self._parse_inline_node_data(
                            data, event, depth + 1, seen, state
                        )
                    )
                else:
                    logger.debug(
                        f"[合并转发读取] 未识别的嵌套转发段，keys={list(data)}"
                    )
                    parts.append("[嵌套转发]")
            elif seg_type in {"node", "nodes"}:
                nested.extend(
                    await self._parse_inline_node_data(
                        data, event, depth + 1, seen, state
                    )
                )
            elif seg_type == "reply":
                continue
            else:
                text = data.get("text")
                if text:
                    parts.append(str(text))
        return "".join(parts).strip(), nested, images

    async def _parse_inline_node_data(
        self,
        data: dict[str, Any],
        event: AstrMessageEvent,
        depth: int,
        seen: set[str],
        state: dict[str, int],
    ) -> list[ForwardMessage]:
        if depth > self._max_depth():
            return [self._marker("[嵌套层数超过上限]", depth)]
        messages = data.get("messages")
        if isinstance(messages, dict):
            messages = messages.get("messages")
        if isinstance(messages, list):
            return await self._parse_payload(
                {"messages": messages}, event, depth, seen, state
            )
        content = data.get("content")
        if content is None:
            content = data.get("message")
        if isinstance(content, dict):
            nested_messages = content.get("messages")
            if isinstance(nested_messages, list):
                return await self._parse_payload(
                    {"messages": nested_messages}, event, depth, seen, state
                )
        if isinstance(content, str):
            sender = data.get("sender")
            sender = sender if isinstance(sender, dict) else {}
            name = str(
                sender.get("card")
                or sender.get("nickname")
                or sender.get("name")
                or data.get("name")
                or sender.get("user_id")
                or ""
            ).strip()
            return [
                ForwardMessage(sender=name, text=content.strip(), depth=depth)
            ]
        if isinstance(content, list):
            text, nested, images = await self._onebot_segments(
                content, event, depth, seen, state
            )
            sender = data.get("sender")
            sender = sender if isinstance(sender, dict) else {}
            name = str(
                sender.get("card")
                or sender.get("nickname")
                or sender.get("name")
                or data.get("name")
                or sender.get("user_id")
                or ""
            ).strip()
            result: list[ForwardMessage] = []
            if text or name or images:
                result.append(
                    ForwardMessage(
                        sender=name, text=text, depth=depth, images=images
                    )
                )
            elif nested:
                result.append(self._marker("[嵌套转发]", depth))
            result.extend(nested)
            return result
        return [self._marker("[嵌套转发]", depth)]

    async def _nodes_messages(
        self,
        component: Node | Nodes,
        event: AstrMessageEvent,
        depth: int = 0,
        seen: set[str] | None = None,
        state: dict[str, int] | None = None,
    ) -> list[ForwardMessage]:
        if depth > self._max_depth():
            return [self._marker("[嵌套层数超过上限]", depth)]
        nodes = component.nodes if isinstance(component, Nodes) else [component]
        current_seen = seen if seen is not None else set()
        current_state = state if state is not None else {"fetches": 0}
        result: list[ForwardMessage] = []
        for node in nodes:
            name = str(node.name or node.uin or "").strip()
            text, nested, images = await self._components_segments(
                node.content or [], event, depth, current_seen, current_state
            )
            try:
                timestamp = int(node.time or 0)
            except (TypeError, ValueError):
                timestamp = 0
            if text or name or images:
                result.append(
                    ForwardMessage(
                        sender=name,
                        text=text,
                        time=timestamp,
                        depth=depth,
                        images=images,
                    )
                )
            elif nested:
                result.append(self._marker("[嵌套转发]", depth))
            result.extend(nested)
        return result

    async def _components_segments(
        self,
        components: list[Any],
        event: AstrMessageEvent,
        depth: int,
        seen: set[str],
        state: dict[str, int],
    ) -> tuple[str, list[ForwardMessage], list[ImageAttachment]]:
        parts: list[str] = []
        nested: list[ForwardMessage] = []
        images: list[ImageAttachment] = []
        for component in components:
            if isinstance(component, Plain):
                parts.append(component.text or "")
            elif isinstance(component, At):
                name = component.name or component.qq or ""
                if name:
                    parts.append(f"@{name} ")
            elif isinstance(component, Json):
                parts.append("[卡片]")
            elif isinstance(component, Image):
                attachment = self._component_image(component)
                if attachment is not None:
                    images.append(attachment)
                parts.append("[图片]")
            elif isinstance(component, Face):
                parts.append("[表情]")
            elif isinstance(component, Record):
                parts.append("[语音]")
            elif isinstance(component, Video):
                parts.append("[视频]")
            elif isinstance(component, File):
                parts.append("[文件]")
            elif isinstance(component, Forward):
                if component.id:
                    nested.extend(
                        await self._fetch_forward(
                            event,
                            str(component.id),
                            depth + 1,
                            seen,
                            state,
                            top_level=False,
                        )
                    )
                else:
                    parts.append("[嵌套转发]")
            elif isinstance(component, (Node, Nodes)):
                nested.extend(
                    await self._nodes_messages(
                        component, event, depth + 1, seen, state
                    )
                )
            elif isinstance(component, Reply):
                continue
            else:
                text = getattr(component, "text", "")
                if text:
                    parts.append(str(text))
        return "".join(parts).strip(), nested, images

    async def _current_messages(
        self, event: AstrMessageEvent
    ) -> list[ForwardMessage]:
        forward_ids, inline_nodes = self._find_targets(event)
        messages: list[ForwardMessage] = []
        seen: set[str] = set()
        state = {"fetches": 0}
        for component in inline_nodes:
            messages.extend(
                await self._nodes_messages(component, event, 0, seen, state)
            )
        for forward_id in forward_ids:
            messages.extend(
                await self._fetch_forward(
                    event, forward_id, 0, seen, state, top_level=True
                )
            )
        return messages

    async def _fetch_group_history(
        self, event: AstrMessageEvent, count: int
    ) -> list[dict[str, Any]]:
        group_id = self._group_id(event)
        client = self._get_client(event)
        if not group_id or client is None:
            return []
        timeout = self._conf_int("forward_timeout_seconds", 10, 1, 60)
        numeric_group = int(group_id) if group_id.isdigit() else group_id
        raw = await asyncio.wait_for(
            client.call_action(
                "get_group_msg_history",
                group_id=numeric_group,
                count=count,
            ),
            timeout=timeout,
        )
        if isinstance(raw, list):
            entries = raw
        elif isinstance(raw, dict):
            entries = raw.get("messages")
            if not isinstance(entries, list) and isinstance(raw.get("data"), dict):
                entries = raw["data"].get("messages")
        else:
            entries = None
        return [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []

    @staticmethod
    def _history_sender_name(message: dict[str, Any]) -> str:
        sender = message.get("sender")
        sender = sender if isinstance(sender, dict) else {}
        return str(
            sender.get("card")
            or sender.get("nickname")
            or sender.get("name")
            or message.get("user_id")
            or ""
        ).strip()

    def _history_forward_cards(
        self, entries: list[dict[str, Any]], days: int
    ) -> list[dict[str, Any]]:
        now = time.time()
        cutoff = now - days * 86400
        cards: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in reversed(entries):
            try:
                timestamp = int(entry.get("time") or 0)
            except (TypeError, ValueError):
                timestamp = 0
            if timestamp and timestamp < cutoff:
                continue
            sender_name = self._history_sender_name(entry)
            user_id = str(entry.get("user_id") or "")
            message_id = entry.get("message_id")
            message = entry.get("message")
            if not isinstance(message, list):
                continue
            for segment in message:
                if not isinstance(segment, dict):
                    continue
                if str(segment.get("type") or "") != "forward":
                    continue
                data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
                forward_id = str(data.get("id") or data.get("message_id") or "").strip()
                if not forward_id or forward_id in seen:
                    continue
                seen.add(forward_id)
                cards.append(
                    {
                        "id": forward_id,
                        "time": timestamp,
                        "sender": sender_name,
                        "user_id": user_id,
                        "message_id": message_id,
                    }
                )
        return cards

    # ------------------------------------------------------------------
    # 工具结果格式化
    # ------------------------------------------------------------------
    def _format_result(self, messages: list[ForwardMessage]) -> str:
        max_messages = self._conf_int("tool_max_messages", 50, 1, 200)
        max_chars = self._conf_int("tool_max_chars", 6000, 500, 20000)
        total = len(messages)
        shown = min(total, max_messages)
        show_sender = self._conf_bool("show_sender", True)
        show_index = self._conf_bool("show_index", True)
        show_time = self._conf_bool("show_time", False)
        empty_text = self._conf_str("empty_message_text", DEFAULT_EMPTY_MESSAGE_TEXT)

        lines: list[str] = []
        title = self._conf_str("title_template", DEFAULT_TITLE_TEMPLATE)
        if title:
            lines.append(fill_placeholders(title, {"total": total, "shown": shown}))

        for index, message in enumerate(messages[:shown], start=1):
            text = (
                (message.text or "")
                .replace("\r\n", " ")
                .replace("\r", " ")
                .replace("\n", " ")
                .strip()
                or empty_text
            )
            prefix: list[str] = []
            if message.depth > 0:
                prefix.append("  " * min(message.depth, 12) + "↳ ")
            if show_index:
                prefix.append(f"{index}. ")
            if show_time and message.time:
                try:
                    prefix.append(time.strftime("[%H:%M] ", time.localtime(message.time)))
                except (OverflowError, OSError, ValueError):
                    pass
            if show_sender and message.sender:
                prefix.append(f"{message.sender}：")
            lines.append("".join(prefix) + text)

        if shown < total:
            truncated = self._conf_str("truncated_text", DEFAULT_TRUNCATED_TEXT)
            if truncated:
                lines.append(
                    fill_placeholders(
                        truncated,
                        {"total": total, "shown": shown, "max": max_messages},
                    )
                )

        result = "\n".join(lines)
        if len(result) > max_chars:
            result = result[:max_chars] + "\n…（内容过长，已截断）"
        return result

    def _error_result(self, exc: Exception) -> str:
        template = self._conf_str("error_reply", DEFAULT_ERROR_REPLY)
        return fill_placeholders(template, {"error": str(exc)[:200]})

    # ------------------------------------------------------------------
    # 只缓存、不回复的消息监听
    # ------------------------------------------------------------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def remember_forward_messages(self, event: AstrMessageEvent):
        """缓存最近收到的合并转发 id，供 LLM 工具稍后调用；不发送任何消息。"""
        try:
            if not self._conf_bool("enabled", True):
                return
            if self._is_self_event(event):
                return
            if not self._allowed(event):
                return
            forward_ids, _ = self._find_targets(event)
            if not forward_ids:
                return
            scope = self._scope(event)
            for forward_id in forward_ids:
                self._remember_forward(scope, forward_id)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"[合并转发读取] 缓存转发失败: {exc}")

    # ------------------------------------------------------------------
    # LLM 工具
    # ------------------------------------------------------------------
    @filter.llm_tool(name="read_forwarded_chat")
    async def read_forwarded_chat(self, event: AstrMessageEvent) -> Any:
        """读取当前对话上下文中的 QQ 合并转发聊天记录内容。

        当用户要求查看、总结、转述某条合并转发记录时调用。
        优先读取当前消息或引用（回复）里附带的转发记录；
        如果当前消息没有转发，则读取最近一条被缓存下来的转发记录。
        返回文本和图片内容，供你直接用于回答用户，不会向聊天发送消息。
        """
        try:
            if not self._conf_bool("enabled", True) or not self._allowed(event):
                return "当前会话未启用合并转发读取。"
            forward_ids, inline_nodes = self._find_targets(event)
            if forward_ids or inline_nodes:
                messages = await self._current_messages(event)
                if not messages:
                    return self._conf_str(
                        "no_content_reply", DEFAULT_NO_CONTENT_REPLY
                    )
            else:
                scope = self._scope(event)
                recent = self._recent_ids(scope)
                if not recent:
                    return self._conf_str("no_record_reply", DEFAULT_NO_RECORD_REPLY)
                messages = await self._fetch_forward(event, recent[0])
                if not messages:
                    return self._conf_str(
                        "no_content_reply", DEFAULT_NO_CONTENT_REPLY
                    )
            return await self._tool_result(messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[合并转发读取] 工具读取失败: {exc}")
            return self._error_result(exc)

    @filter.llm_tool(name="read_forwarded_chat_by_index")
    async def read_forwarded_chat_by_index(
        self, event: AstrMessageEvent, index: int
    ) -> Any:
        """按序号读取最近转发过的 QQ 合并转发聊天记录。

        Args:
            index(number): 最近转发记录的序号，0 表示最近一条，1 表示上一条，以此类推。
        """
        try:
            if not self._conf_bool("enabled", True) or not self._allowed(event):
                return "当前会话未启用合并转发读取。"
            scope = self._scope(event)
            recent = self._recent_ids(scope)
            if index < 0 or index >= len(recent):
                return f"没有序号为 {index} 的最近转发记录（当前缓存 {len(recent)} 条）。"
            messages = await self._fetch_forward(event, recent[index])
            if not messages:
                return self._conf_str("no_content_reply", DEFAULT_NO_CONTENT_REPLY)
            return await self._tool_result(messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[合并转发读取] 按序号读取失败: {exc}")
            return self._error_result(exc)

    @filter.llm_tool(name="search_forwarded_chat")
    async def search_forwarded_chat(
        self, event: AstrMessageEvent, keyword: str
    ) -> Any:
        """在最近转发过的 QQ 合并转发记录中按关键词查找内容。

        Args:
            keyword(string): 要在聊天记录正文中查找的关键词，例如人物昵称、事件关键词。
        """
        try:
            if not self._conf_bool("enabled", True) or not self._allowed(event):
                return "当前会话未启用合并转发读取。"
            keyword = (keyword or "").strip()
            if not keyword:
                return "请提供要查找的关键词。"
            folded_keyword = keyword.casefold()
            scope = self._scope(event)
            forward_ids, inline_nodes = self._find_targets(event)
            candidates: list[tuple[str, str]] = []
            for component in inline_nodes:
                messages = await self._nodes_messages(
                    component, event, 0, set(), {"fetches": 0}
                )
                text = "\n".join(message.text for message in messages)
                if folded_keyword in text.casefold():
                    return await self._tool_result(messages)
            for forward_id in forward_ids:
                candidates.append(("id", forward_id))
            for forward_id in self._recent_ids(scope):
                if all(
                    not (kind == "id" and value == forward_id)
                    for kind, value in candidates
                ):
                    candidates.append(("id", forward_id))

            limit = self._conf_int("keyword_search_limit", 5, 1, 20)
            for kind, value in candidates[:limit]:
                try:
                    messages = await self._fetch_forward(event, value)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[合并转发读取] 关键词搜索读取失败: {exc}")
                    continue
                text = "\n".join(message.text for message in messages)
                if folded_keyword in text.casefold():
                    return await self._tool_result(messages)
            return f"最近转发的记录中没有找到包含「{keyword}」的内容。"
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[合并转发读取] 关键词搜索失败: {exc}")
            return self._error_result(exc)

    @filter.llm_tool(name="search_group_forwards")
    async def search_group_forwards(
        self,
        event: AstrMessageEvent,
        days: int,
        keyword: str,
        sender: str,
    ) -> Any:
        """在群聊历史消息中查找并读取合并转发聊天记录。

        当用户要求总结“这几天的聊天记录”、查看历史转发内容，
        或询问某人（例如“耄耋每条”）转发的聊天记录内容时调用。
        会从群历史消息中找出转发卡片并逐个展开，支持嵌套和图片。
        注意：这不是最近缓存，而是回查群聊历史。

        Args:
            days(number): 向前回溯的天数，例如 7 表示最近 7 天。
            keyword(string): 可选关键词，只返回正文包含该关键词的转发；不筛选时传空字符串。
            sender(string): 可选发送者昵称或 QQ 号；不筛选时传空字符串。
        """
        try:
            if not self._conf_bool("enabled", True) or not self._allowed(event):
                return "当前会话未启用合并转发读取。"
            if not self._conf_bool("history_enable", True):
                return "历史转发查询未启用。"
            if not self._group_id(event):
                return "历史转发查询仅支持群聊。"
            try:
                days = int(days)
            except (TypeError, ValueError):
                days = 7
            days = max(1, min(30, days))
            keyword = (keyword or "").strip()
            sender = (sender or "").strip()
            max_history = self._conf_int("history_max_messages", 200, 50, 200)
            entries = await self._fetch_group_history(event, max_history)
            if not entries:
                return "没有读取到群历史消息，无法查找历史转发。"
            cards = self._history_forward_cards(entries, days)
            if not cards:
                return f"最近 {days} 天内没有找到合并转发记录。"
            if sender:
                folded_sender = sender.casefold()
                cards = [
                    card
                    for card in cards
                    if folded_sender in str(card.get("sender") or "").casefold()
                    or folded_sender == str(card.get("user_id") or "")
                ]
                if not cards:
                    return f"最近 {days} 天内没有找到「{sender}」转发的合并转发。"

            max_scan = self._conf_int("history_max_scan", 30, 1, 200)
            max_forwards = self._conf_int("history_max_forwards", 8, 1, 30)
            max_chars = self._conf_int("history_max_chars", 12000, 1000, 50000)
            sections: list[str] = []
            all_messages: list[ForwardMessage] = []
            matched = 0
            scanned = 0
            skipped_scan = 0
            for card in cards[:max_scan]:
                scanned += 1
                try:
                    messages = await self._fetch_forward(event, card["id"])
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[合并转发读取] 历史转发读取失败: {exc}")
                    continue
                if not messages:
                    continue
                body = self._format_result(messages)
                if keyword and keyword.casefold() not in body.casefold():
                    continue
                matched += 1
                timestamp = int(card.get("time") or 0)
                when = (
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(timestamp))
                    if timestamp
                    else "时间未知"
                )
                who = str(card.get("sender") or "未知")
                section = (
                    f"【历史转发 {matched}】{when} · {who} · 共 {len(messages)} 条\n"
                    + body
                )
                used = sum(len(item) for item in sections)
                if used + len(section) > max_chars:
                    skipped_scan = True
                    sections.append(
                        "…（历史转发内容过长，后续已省略；可缩小天数或指定发送者/关键词）"
                    )
                    break
                sections.append(section)
                all_messages.extend(messages)
                if matched >= max_forwards:
                    break
            if not sections:
                if keyword:
                    return (
                        f"最近 {days} 天内的最近 {scanned} 条转发中，"
                        f"没有找到包含「{keyword}」的内容。"
                    )
                return "最近这些转发中没有可读取的内容。"

            summary = (
                f"最近 {days} 天内共有 {len(cards)} 条转发，"
                f"本次读取了其中 {matched} 条（按时间从新到旧）"
            )
            if keyword:
                summary += f"，关键词「{keyword}」"
            if sender:
                summary += f"，发送者「{sender}」"
            if len(cards) > max_scan and not skipped_scan:
                summary += f"；仅检查了最近 {max_scan} 条"
            text = summary + "：\n\n" + "\n\n".join(sections)
            return await self._build_tool_result(text, all_messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[合并转发读取] 历史转发查询失败: {exc}")
            return self._error_result(exc)
