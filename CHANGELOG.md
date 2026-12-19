# 更新日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## 2.3.1 — 2026-12-18

- 修复图片下载被截断为 16KB 的问题：改用分块读取完整响应，避免 AstrBot 因图片不完整而跳过视觉输入。
- 图片下载增加单张最大字节数限制与 MIME 探测。
- 补充仓库文档、单元测试与安全说明。

## 2.3.0 — 2026-12-18

- 新增 `search_group_forwards` 工具：读取群历史消息，按天数、发送者、关键词筛选合并转发并展开。
- 历史查询不依赖最近缓存，可回答“这几天的聊天记录”“某某转发的记录”等问题。
- 新增历史查询配置项：`history_enable`、`history_max_messages`、`history_max_scan`、`history_max_forwards`、`history_max_chars`。

## 2.2.0 — 2026-12-18

- 转发中的图片现在以 `ImageContent` 形式返回给 LLM，不再只显示文字占位符。
- 图片支持 URL、本地路径和 base64，并受 `tool_max_images` / `image_max_bytes` 限制。
- 新增 `tool_max_images`、`image_max_bytes` 配置。

## 2.1.2 — 2026-12-18

- 支持 `viewMultiMsg` XML 卡片预览，无法继续展开时返回标题/摘要预览，而不是完全丢失。

## 2.1.1 — 2026-12-18

- 支持嵌套转发以 `forward.data.content` / `messages` 内联节点返回的情况。
- 支持 `com.tencent.multimsg` JSON 卡片中的 `resid`。
- 当嵌套 id 请求失败时回退到内联内容。

## 2.1.0 — 2026-12-12

- 嵌套合并转发递归展开，使用 `↳` 缩进显示。
- 新增 `max_nested_depth` 与 `max_nested_fetches` 配置，带循环引用保护。

## 2.0.0 — 2026-12-12

- 从聊天指令插件改为**仅供 LLM 调用的工具插件**，不注册任何聊天指令，不主动发送消息。
- 提供 `read_forwarded_chat`、`read_forwarded_chat_by_index`、`search_forwarded_chat` 三个工具。
- 增加最近转发缓存（30 分钟 / 5 条）与群/用户过滤。

## 1.0.0 — 2026-12-12

- 初始版本：通过命令读取合并转发正文。
