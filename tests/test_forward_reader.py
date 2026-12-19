# -*- coding: utf-8 -*-
"""合并转发读取插件单元测试（不依赖 AstrBot 安装）。

测试在导入 main.py 前注入最小 AstrBot 接口桩；运行时需要 aiohttp / mcp
（AstrBot 自带依赖，也可在仓库外单独安装后运行）。

运行：python -m unittest discover -s tests -v
"""

import asyncio
import importlib.util
import json
import sys
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _install_astrbot_stubs():
    class Component:
        pass

    class Forward(Component):
        def __init__(self, id=None):
            self.id = id

    class Reply(Component):
        def __init__(self, id=None, chain=None, sender_id=None):
            self.id = id
            self.chain = chain or []
            self.sender_id = sender_id

    class Node(Component):
        def __init__(self, content=None, name="", uin="", time=0):
            self.content = content or []
            self.name = name
            self.uin = uin
            self.time = time

    class Nodes(Component):
        def __init__(self, nodes=None):
            self.nodes = nodes or []

    class Plain(Component):
        def __init__(self, text=""):
            self.text = text

    class At(Component):
        def __init__(self, qq=None, name=""):
            self.qq = qq
            self.name = name

    class Image(Component):
        def __init__(self, url="", file="", path=""):
            self.url = url
            self.file = file
            self.path = path

    class Json(Component):
        pass

    class Face(Component):
        pass

    class Record(Component):
        pass

    class Video(Component):
        pass

    class File(Component):
        pass

    class AstrMessageEvent:
        pass

    class Star:
        def __init__(self, context=None):
            self.context = context

    class _Filter:
        EventMessageType = types.SimpleNamespace(ALL="all")

        @staticmethod
        def llm_tool(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

        @staticmethod
        def event_message_type(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

    logger = types.SimpleNamespace(
        warning=lambda *a, **k: None,
        info=lambda *a, **k: None,
        error=lambda *a, **k: None,
        debug=lambda *a, **k: None,
    )

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []

    api = types.ModuleType("astrbot.api")
    api.logger = logger

    event_mod = types.ModuleType("astrbot.api.event")
    event_mod.AstrMessageEvent = AstrMessageEvent
    event_mod.filter = _Filter

    star_mod = types.ModuleType("astrbot.api.star")
    star_mod.Context = type("Context", (), {})
    star_mod.Star = Star

    components = types.ModuleType("astrbot.api.message_components")
    for name, cls in {
        "At": At,
        "Face": Face,
        "File": File,
        "Forward": Forward,
        "Image": Image,
        "Json": Json,
        "Node": Node,
        "Nodes": Nodes,
        "Plain": Plain,
        "Record": Record,
        "Reply": Reply,
        "Video": Video,
    }.items():
        setattr(components, name, cls)

    sys.modules["astrbot"] = astrbot
    sys.modules["astrbot.api"] = api
    sys.modules["astrbot.api.event"] = event_mod
    sys.modules["astrbot.api.star"] = star_mod
    sys.modules["astrbot.api.message_components"] = components


_install_astrbot_stubs()

# 从 AstrBot API 桩导入测试使用的组件类型（与被测插件使用的类型一致）
from astrbot.api.message_components import (  # noqa: E402
    Forward,
    Node,
    Nodes,
    Plain,
    Reply,
)

_spec = importlib.util.spec_from_file_location("forward_reader_under_test", ROOT / "main.py")
mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mod
_spec.loader.exec_module(mod)

PASSED = []

def ok(name):
    PASSED.append(name)
    print(f"PASS  {name}")


class FakeBot:
    def __init__(self, payloads=None, exc=None, history=None):
        self.payloads = payloads or {}
        self.exc = exc
        self.history = history or []
        self.calls = []

    async def call_action(self, action, **kwargs):
        self.calls.append((action, kwargs))
        if self.exc is not None:
            raise self.exc
        if action == "get_group_msg_history":
            return {"messages": self.history}
        forward_id = kwargs.get("id") or kwargs.get("message_id")
        return self.payloads.get(forward_id, {"messages": []})


class Event:
    def __init__(
        self,
        text="",
        cards=None,
        group="123456",
        uid="1001",
        name="甲",
        self_id="9999",
        platform="aiocqhttp",
        bot=None,
    ):
        self.text = text
        self.cards = list(cards or [])
        self.group = group
        self.uid = uid
        self.name = name
        self.self_id = self_id
        self.platform = platform
        self.bot = bot
        self.stopped = False

    def get_message_str(self):
        return self.text

    def get_messages(self):
        return self.cards

    def get_group_id(self):
        return self.group

    def get_session_id(self):
        return f"group_{self.group}" if self.group else f"private_{self.uid}"

    def get_sender_id(self):
        return self.uid

    def get_sender_name(self):
        return self.name

    def get_self_id(self):
        return self.self_id

    def get_platform_name(self):
        return self.platform

    def get_platform_id(self):
        return "p1"

    def is_private_chat(self):
        return not self.group

    def stop_event(self):
        self.stopped = True


def new_plugin(config=None):
    plugin = mod.ForwardReader.__new__(mod.ForwardReader)
    plugin.context = None
    plugin.config = dict(config or {})
    plugin._recent = {}
    return plugin


FWD1 = {
    "messages": [
        {
            "sender": {"nickname": "柑橘味香气"},
            "message": [{"type": "text", "data": {"text": "我有一个问题。"}}],
        },
        {
            "sender": {"nickname": "穆梓～瑜澈"},
            "message": [{"type": "text", "data": {"text": "临时改地点到1楼了"}}],
        },
        {
            "sender": {"nickname": "谐光向量"},
            "message": [
                {"type": "at", "data": {"qq": "537"}},
                {"type": "text", "data": {"text": " 你们群主是个傻卵"}},
            ],
        },
    ]
}
FWD2 = {
    "messages": [
        {
            "sender": {"nickname": "A"},
            "message": [{"type": "text", "data": {"text": "不知道模联占位"}}],
        },
        {
            "sender": {"nickname": "B"},
            "message": [{"type": "text", "data": {"text": "明天下午开会"}}],
        },
    ]
}


def test_tool_direct_and_reply():
    async def scenario():
        bot = FakeBot({"fw1": FWD1})
        plugin = new_plugin()
        event = Event(cards=[Forward(id="fw1")], bot=bot)
        result = await plugin.read_forwarded_chat(event)
        assert "柑橘味香气" in result and "@537" in result, result
        assert "合并转发内容" in result

        reply = Reply(id="m1", chain=[Forward(id="fw1")], sender_id="2001")
        event = Event(cards=[reply], bot=FakeBot({"fw1": FWD1}))
        result = await plugin.read_forwarded_chat(event)
        assert "临时改地点" in result
        ok("工具读取当前转发/引用转发")

    asyncio.run(scenario())


def test_cache_and_index():
    async def scenario():
        plugin = new_plugin()
        bot = FakeBot({"fw1": FWD1, "fw2": FWD2})
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="fw1")], bot=bot)
        )
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="fw2")], bot=bot)
        )
        scope = "aiocqhttp:group:123456"
        assert [item[0] for item in plugin._recent[scope]] == ["fw2", "fw1"]

        event = Event(bot=bot)
        latest = await plugin.read_forwarded_chat(event)
        assert "不知道模联占位" in latest

        older = await plugin.read_forwarded_chat_by_index(event, 1)
        assert "柑橘味香气" in older

        out_of_range = await plugin.read_forwarded_chat_by_index(event, 9)
        assert "没有序号" in out_of_range
        ok("监听缓存 / 默认最近一条 / 按序号读取")

    asyncio.run(scenario())


def test_search():
    async def scenario():
        plugin = new_plugin()
        bot = FakeBot({"fw1": FWD1, "fw2": FWD2})
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="fw1")], bot=bot)
        )
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="fw2")], bot=bot)
        )
        event = Event(bot=bot)
        result = await plugin.search_forwarded_chat(event, "模联")
        assert "不知道模联占位" in result
        assert "柑橘味香气" not in result

        result = await plugin.search_forwarded_chat(event, "不存在")
        assert "没有找到" in result
        ok("关键词搜索最近记录")

    asyncio.run(scenario())


def test_no_record_empty_error():
    async def scenario():
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(Event())
        assert "没有可读取" in result

        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="empty")], bot=FakeBot({"empty": {"messages": []}}))
        )
        assert "没有可显示" in result

        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="bad")], bot=FakeBot(exc=RuntimeError("boom")))
        )
        assert "读取合并转发失败" in result and "boom" in result
        ok("无记录 / 空内容 / 读取失败提示")

    asyncio.run(scenario())


def test_inline_nodes_and_filters():
    async def scenario():
        plugin = new_plugin()
        node = Node(content=[Plain("hello")], name="A")
        result = await plugin.read_forwarded_chat(
            Event(cards=[Nodes([node])])
        )
        assert "A：hello" in result, result

        plugin = new_plugin({"group_blacklist": ["123456"]})
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="fw1")], bot=FakeBot({"fw1": FWD1}))
        )
        assert "未启用" in result
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="fw1")], bot=FakeBot({"fw1": FWD1}))
        )
        assert plugin._recent == {}
        ok("内联 Nodes / 黑名单")

    asyncio.run(scenario())


def test_truncate_and_time():
    async def scenario():
        payload = {
            "messages": [
                {
                    "sender": {"nickname": f"用户{i}"},
                    "message": [{"type": "text", "data": {"text": "x" * 100}}],
                }
                for i in range(10)
            ]
        }
        plugin = new_plugin({"tool_max_messages": 3, "tool_max_chars": 500})
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="fw9")], bot=FakeBot({"fw9": payload}))
        )
        assert "仅显示前 3 条" in result, result
        assert result.count("用户") >= 3
        ok("条数与字数限制")

    asyncio.run(scenario())


def test_nested_forwards():
    async def scenario():
        inner = {
            "messages": [
                {
                    "sender": {"nickname": "第二层"},
                    "message": [
                        {"type": "text", "data": {"text": "内层消息"}},
                        {"type": "forward", "data": {"id": "n2"}},
                    ],
                }
            ]
        }
        deepest = {
            "messages": [
                {
                    "sender": {"nickname": "第三层"},
                    "message": [{"type": "text", "data": {"text": "最深层内容"}}],
                }
            ]
        }
        outer = {
            "messages": [
                {
                    "sender": {"nickname": "外层"},
                    "message": [
                        {"type": "text", "data": {"text": "外层消息"}},
                        {"type": "forward", "data": {"id": "n1"}},
                    ],
                }
            ]
        }
        bot = FakeBot({"top": outer, "n1": inner, "n2": deepest})
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="top")], bot=bot)
        )
        assert "外层消息" in result, result
        assert "内层消息" in result, result
        assert "最深层内容" in result, result
        assert "↳" in result, result

        # 关键词能搜到嵌套层里的内容
        await plugin.remember_forward_messages(
            Event(cards=[Forward(id="top")], bot=bot)
        )
        result = await plugin.search_forwarded_chat(Event(bot=bot), "最深层")
        assert "最深层内容" in result, result

        # 限制层数时给出提示，不无限递归
        plugin = new_plugin({"max_nested_depth": 1})
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="top")], bot=bot)
        )
        assert "内层消息" in result, result
        assert "嵌套层数超过上限" in result, result
        assert "最深层内容" not in result

        # 循环引用保护
        cycle = {
            "messages": [
                {
                    "sender": {"nickname": "循环"},
                    "message": [
                        {"type": "text", "data": {"text": "循环记录"}},
                        {"type": "forward", "data": {"id": "cycle"}},
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="cycle")], bot=FakeBot({"cycle": cycle}))
        )
        assert "循环转发" in result, result

        # 内联 Node 中再嵌套 Forward
        node = Node(content=[Plain("外层文本"), Forward(id="n1")], name="A")
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Nodes([node])], bot=FakeBot({"n1": inner, "n2": deepest}))
        )
        assert "外层文本" in result and "最深层内容" in result, result

        # 部分 OneBot 实现把嵌套转发直接放在 forward 段的 content 里，没有独立 id
        inline_nested = {
            "messages": [
                {
                    "sender": {"nickname": "外层"},
                    "message": [
                        {"type": "text", "data": {"text": "外层消息"}},
                        {
                            "type": "forward",
                            "data": {
                                "content": [
                                    {
                                        "type": "node",
                                        "data": {
                                            "sender": {"nickname": "内联层"},
                                            "content": [
                                                {
                                                    "type": "text",
                                                    "data": {"text": "内联嵌套内容"},
                                                }
                                            ],
                                        },
                                    }
                                ]
                            },
                        },
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(
                cards=[Forward(id="inlineouter")],
                bot=FakeBot({"inlineouter": inline_nested}),
            )
        )
        assert "内联嵌套内容" in result, result

        # 同时带 id 但接口取不到时，回退到 forward.data.content
        inline_with_id = {
            "messages": [
                {
                    "sender": {"nickname": "外层"},
                    "message": [
                        {
                            "type": "forward",
                            "data": {
                                "id": "missing",
                                "content": [
                                    {
                                        "type": "node",
                                        "data": {
                                            "sender": {"nickname": "内联层"},
                                            "content": [
                                                {
                                                    "type": "text",
                                                    "data": {"text": "回退内联内容"},
                                                }
                                            ],
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(
                cards=[Forward(id="inlineouter2")],
                bot=FakeBot({"inlineouter2": inline_with_id}),
            )
        )
        assert "回退内联内容" in result, result

        # 嵌套转发被包装成 JSON 卡片（com.tencent.multimsg + resid）时也能读取
        json_outer = {
            "messages": [
                {
                    "sender": {"nickname": "外层"},
                    "message": [
                        {"type": "text", "data": {"text": "外层JSON消息"}},
                        {
                            "type": "json",
                            "data": {
                                "data": json.dumps(
                                    {
                                        "app": "com.tencent.multimsg",
                                        "meta": {"detail": {"resid": "jsonnested"}},
                                    },
                                    ensure_ascii=False,
                                )
                            },
                        },
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(
                cards=[Forward(id="jsonouter")],
                bot=FakeBot({"jsonouter": json_outer, "jsonnested": FWD1}),
            )
        )
        assert "外层JSON消息" in result and "柑橘味香气" in result, result

        # viewMultiMsg XML 卡片（m_resid 为空）至少给出预览，而不是完全丢失
        xml_outer = {
            "messages": [
                {
                    "sender": {"nickname": "外层"},
                    "message": [
                        {
                            "type": "xml",
                            "data": {
                                "data": (
                                    "<?xml version='1.0' encoding='UTF-8' standalone=\"yes\"?> "
                                    "<msg serviceID=\"35\" templateID=\"1\" action=\"viewMultiMsg\" "
                                    "brief=\"[聊天记录]\" m_fileName=\"aaca0695-test\" m_resid=\"\" "
                                    "tSum=\"1\" flag=\"3\"><item layout=\"1\">"
                                    "<title color=\"#000000\" size=\"34\">群聊的聊天记录</title>"
                                    "<title color=\"#777777\" size=\"26\">小明: [图片]</title>"
                                    "<hr></hr><summary color=\"#808080\">查看1条转发消息</summary>"
                                    "</item><source name=\"群聊的聊天记录\"></source></msg>"
                                ),
                                "resid": 35,
                            },
                        }
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(
                cards=[Forward(id="xmlouter")],
                bot=FakeBot({"xmlouter": xml_outer}),
            )
        )
        assert "小明" in result and "[图片]" in result, result
        assert "查看1条转发消息" in result, result

        ok("嵌套转发递归读取 / 关键词搜索嵌套 / 层数限制 / 循环保护 / 内联嵌套 / forward.content 嵌套 / JSON 卡片嵌套 / XML 预览")

    asyncio.run(scenario())


def test_images_to_llm():
    async def scenario():
        # 1x1 PNG
        png = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
            "/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
        )
        payload = {
            "messages": [
                {
                    "sender": {"nickname": "图"},
                    "message": [
                        {"type": "text", "data": {"text": "看这张图"}},
                        {"type": "image", "data": {"base64": png}},
                    ],
                }
            ]
        }
        plugin = new_plugin()
        result = await plugin.read_forwarded_chat(
            Event(cards=[Forward(id="img")], bot=FakeBot({"img": payload}))
        )
        assert hasattr(result, "content"), type(result)
        assert result.content[0].type == "text"
        assert "看这张图" in result.content[0].text
        assert result.content[1].type == "image"
        assert result.content[1].data == png
        ok("图片作为 ImageContent 返回给 LLM")

    asyncio.run(scenario())


def test_history_search():
    async def scenario():
        now = int(time.time())
        old = now - 20 * 86400
        history = [
            {
                "time": old,
                "message_id": 1,
                "user_id": 1001,
                "sender": {"nickname": "耄耋每条"},
                "message": [{"type": "forward", "data": {"id": "old"}}],
            },
            {
                "time": now - 3600,
                "message_id": 2,
                "user_id": 1001,
                "sender": {"nickname": "耄耋每条"},
                "message": [{"type": "forward", "data": {"id": "h1"}}],
            },
            {
                "time": now - 7200,
                "message_id": 3,
                "user_id": 1002,
                "sender": {"nickname": "别人"},
                "message": [{"type": "forward", "data": {"id": "h2"}}],
            },
            {
                "time": now - 10800,
                "message_id": 4,
                "user_id": 1001,
                "sender": {"nickname": "耄耋每条"},
                "message": [{"type": "forward", "data": {"id": "h3"}}],
            },
        ]
        bot = FakeBot(
            {
                "old": FWD1,
                "h1": {
                    "messages": [
                        {
                            "sender": {"nickname": "甲"},
                            "message": [{"type": "text", "data": {"text": "历史转发一"}}],
                        }
                    ]
                },
                "h2": {
                    "messages": [
                        {
                            "sender": {"nickname": "乙"},
                            "message": [{"type": "text", "data": {"text": "别人的转发"}}],
                        }
                    ]
                },
                "h3": {
                    "messages": [
                        {
                            "sender": {"nickname": "甲"},
                            "message": [{"type": "text", "data": {"text": "历史转发三"}}],
                        }
                    ]
                },
            },
            history=history,
        )
        plugin = new_plugin()
        event = Event(bot=bot)

        result = await plugin.search_group_forwards(event, 7, "", "耄耋每条")
        text = result if isinstance(result, str) else result.content[0].text
        assert "历史转发一" in text and "历史转发三" in text, text
        assert "别人的转发" not in text and "柑橘味香气" not in text

        result = await plugin.search_group_forwards(event, 7, "", "")
        text = result if isinstance(result, str) else result.content[0].text
        assert "历史转发一" in text and "别人的转发" in text, text
        assert "柑橘味香气" not in text  # 20 天前的不在 7 天范围内

        result = await plugin.search_group_forwards(event, 7, "历史转发三", "")
        text = result if isinstance(result, str) else result.content[0].text
        assert "历史转发三" in text, text
        assert "历史转发一" not in text

        result = await plugin.search_group_forwards(event, 7, "不存在", "")
        assert "没有找到" in result

        # 非群聊不查询历史
        result = await plugin.search_group_forwards(Event(group="", bot=bot), 7, "", "")
        assert "仅支持群聊" in result

        ok("历史群消息中查找转发 / 发送者筛选 / 时间范围 / 关键词")

    asyncio.run(scenario())


def main():
    test_tool_direct_and_reply()
    test_cache_and_index()
    test_search()
    test_no_record_empty_error()
    test_inline_nodes_and_filters()
    test_truncate_and_time()
    test_nested_forwards()
    test_images_to_llm()
    test_history_search()
    print(f"\n全部通过：{len(PASSED)} 项")

class TestForwardReader(unittest.TestCase):
    def test_direct_and_reply(self):
        test_tool_direct_and_reply()

    def test_cache_and_index(self):
        test_cache_and_index()

    def test_search(self):
        test_search()

    def test_no_record_empty_error(self):
        test_no_record_empty_error()

    def test_inline_nodes_and_filters(self):
        test_inline_nodes_and_filters()

    def test_truncate_and_time(self):
        test_truncate_and_time()

    def test_nested_forwards(self):
        test_nested_forwards()

    def test_images_to_llm(self):
        test_images_to_llm()

    def test_history_search(self):
        test_history_search()


if __name__ == "__main__":
    unittest.main(verbosity=2)
