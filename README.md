<p align="center">
  <img src="logo.png" width="140" height="140" alt="合并转发读取插件 Logo">
</p>

# AstrBot 合并转发读取（LLM 工具）

`astrbot_plugin_forward_reader` 是一个**仅供 LLM 调用**的 AstrBot 插件，用来读取 QQ 合并转发聊天记录的正文、嵌套记录、历史转发和图片。

- 不注册任何聊天指令
- 不会主动发送聊天消息
- 只提供 LLM 工具，由模型在用户要求查看、总结或转述合并转发时调用
- 支持递归展开嵌套合并转发
- 支持把转发中的图片作为图片内容交给支持视觉的模型
- 支持回查群历史消息中的转发（例如“总结一下这几天的聊天记录”）

> 当前版本：2.3.1
>
> 适用 AstrBot：`>=4.30.0,<5`，仅支持 `aiocqhttp`（OneBot V11）适配器。

## 为什么需要

QQ 的「群聊的聊天记录」在 AstrBot 里通常只有一个 `Forward(id)` 组件，正文不在 `message_str` 里，模型默认看不到里面写了什么。

本插件通过 OneBot V11 的 `get_forward_msg` 拉取正文，解析为文本后作为工具结果返回给 LLM；如果转发中包含图片，还会将其中的图片作为 `ImageContent` 交给 AstrBot 的模型上下文。

## 提供的工具

| 工具 | 参数 | 用途 |
|---|---|---|
| `read_forwarded_chat` | 无 | 读取当前消息/引用（回复）里附带的转发；没有则读取最近一条缓存 |
| `read_forwarded_chat_by_index` | `index` | 按序号读取最近缓存，`0` 为最近一条，`1` 为上一条 |
| `search_forwarded_chat` | `keyword` | 在最近缓存的转发中按关键词查找 |
| `search_group_forwards` | `days`、`keyword`、`sender` | 回查群历史消息中的转发卡片，按天数/发送者/关键词筛选并展开 |

模型会在这些场景自行调用：

- 用户引用/回复了一条合并转发记录并问“这里面说了什么”；
- 用户刚转发过记录，然后问“总结一下刚才的聊天记录”；
- 用户说“第二条记录”“那个提到某某的记录”等；
- 用户问“总结一下这几天的聊天记录”“某某转发的聊天记录里都是些啥”。

> 这些是**给模型看的工具**，不需要用户输入任何指令。用户的自然语言提问即可。

### 历史查询参数

`search_group_forwards` 的三个参数都需要提供：

| 参数 | 说明 |
|---|---|
| `days` | 向前回溯天数，例如 `7` 表示最近 7 天；范围 1–30 |
| `keyword` | 只返回正文包含该关键词的转发；不筛选时传空字符串 `""` |
| `sender` | 按发送者昵称或 QQ 号筛选；不筛选时传空字符串 `""` |

示例调用（LLM 自动生成，不是聊天指令）：

```text
search_group_forwards(days=7, keyword="", sender="")
search_group_forwards(days=7, keyword="", sender="张三")
search_group_forwards(days=7, keyword="模联", sender="")
```

## 安装

### 方式一：放入插件目录

将整个 `astrbot_plugin_forward_reader` 目录放入 AstrBot 的 `data/plugins/`：

```text
<AstrBot>/data/plugins/astrbot_plugin_forward_reader/
├── main.py
├── metadata.yaml
├── _conf_schema.json
├── __init__.py
├── requirements.txt
├── logo.png
└── README.md
```

然后在 AstrBot WebUI → 插件 页面点击重载。**重载插件不需要重启 AstrBot 进程**。

### 方式二：上传 ZIP

将本仓库打包为 ZIP（根目录直接包含 `main.py`、`metadata.yaml` 等），在 AstrBot WebUI 插件页上传并重载。

### 方式三：从 GitHub 克隆

```bash
cd <AstrBot>/data/plugins
git clone https://github.com/BYGLY/astrbot_plugin_forward_reader.git
```

然后在 WebUI 重载插件。

### 依赖

- AstrBot `>=4.30.0,<5`
- 插件使用 AstrBot 自带的 `aiohttp` 与 `mcp` 包，不需要额外安装第三方依赖。
- QQ/OneBot 客户端需要实现 `get_forward_msg`；历史查询还需要实现 `get_group_msg_history`。

## 配置

进入 AstrBot WebUI → 插件 → **合并转发读取（LLM 工具）** → 配置。

### 开关与访问控制

| 配置 | 默认 | 说明 |
|---|---|---|
| `enabled` | 开 | 工具总开关 |
| `private_enable` | 开 | 是否允许私聊使用 |
| `group_whitelist` | 空 | 群聊白名单；留空表示所有群生效 |
| `group_blacklist` | 空 | 群聊黑名单；这些群的转发不会被缓存或读取 |
| `user_blacklist` | 空 | 用户黑名单；这些用户触发的读取请求会被拒绝 |

### 最近转发缓存（仅用于当前/最近上下文）

| 配置 | 默认 | 说明 |
|---|---|---|
| `cache_ttl_seconds` | `1800` | 最近转发缓存有效期（秒），默认 30 分钟 |
| `max_cached_forwards` | `5` | 最多缓存多少条最近转发 |
| `keyword_search_limit` | `5` | `search_forwarded_chat` 最多读取几条最近转发 |

> 最近缓存只保存在内存里，AstrBot 重启或插件重载后会清空。**多天以前的历史转发不依赖这个缓存**，请使用 `search_group_forwards`。

### 群历史查询

| 配置 | 默认 | 说明 |
|---|---|---|
| `history_enable` | 开 | 是否允许 `search_group_forwards` 回查群历史 |
| `history_max_messages` | `200` | 历史查询最多读取多少条群消息（从最新向前） |
| `history_max_scan` | `30` | 最多检查多少条历史转发卡片 |
| `history_max_forwards` | `8` | 一次历史查询最多展开并返回几条转发 |
| `history_max_chars` | `12000` | 历史转发返回给 LLM 的最大总字符数 |

### 嵌套转发与返回格式

| 配置 | 默认 | 说明 |
|---|---|---|
| `max_nested_depth` | `50` | 嵌套转发最大展开层数 |
| `max_nested_fetches` | `100` | 一次读取最多拉取多少个转发接口（包含嵌套） |
| `tool_max_messages` | `50` | 单条/单次结果返回给 LLM 的最大消息条数 |
| `tool_max_chars` | `6000` | 返回给 LLM 的最大字符数 |
| `tool_max_images` | `4` | 一次最多返回几张图片；`0` 表示不返回图片 |
| `image_max_bytes` | `5000000` | 单张图片最大字节数 |
| `forward_timeout_seconds` | `10` | 读取转发/群历史接口超时（秒） |
| `show_sender` | 开 | 返回内容中显示发送者昵称 |
| `show_index` | 开 | 返回内容中显示消息序号 |
| `show_time` | 关 | 返回内容中显示消息时间 |
| `title_template` | `合并转发内容（共 {total} 条）` | 返回内容标题；支持 `{total}` `{shown}` 占位符 |
| `truncated_text` | `… 共 {total} 条，仅显示前 {shown} 条` | 条数截断提示 |
| `empty_message_text` | `（空消息）` | 空消息占位符 |
| `no_record_reply` | `当前上下文没有可读取的合并转发记录。` | 找不到转发时返回给模型的提示 |
| `no_content_reply` | `该转发记录中没有可显示的文本内容。` | 转发无可读内容时的提示 |
| `error_reply` | `读取合并转发失败：{error}` | 读取失败时返回给模型的提示 |

## 工作原理

1. AstrBot 收到合并转发时，消息中通常只有 `Forward(id)` 组件。
2. 插件用一个**不回复任何消息**的消息监听器缓存最近转发的 id（内存中，按会话隔离）。
3. 模型调用工具时：
   - 优先读取当前消息或 `Reply` 链中的转发；
   - 没有当前转发时，读取最近缓存；
   - 历史查询调用 `get_group_msg_history`，从群消息中找出转发卡片，再逐个调用 `get_forward_msg`。
4. 解析 `get_forward_msg` 返回的节点：
   - 支持 `forward` / `forward_msg` 嵌套；
   - 支持 `forward.data.content` / `messages` 内联节点；
   - 支持 `node` / `nodes`、`json`（`com.tencent.multimsg` + `resid`）；
   - 支持 `xml` 的 `viewMultiMsg` 卡片预览；
   - 识别循环引用、最大层数与总拉取次数。
5. 文本以 `str` 返回；有图片时返回 `mcp.types.CallToolResult`，其中包含 `TextContent` 与 `ImageContent`，由 AstrBot 追加到模型上下文。

### 嵌套输出示例

```text
合并转发内容（共 6 条）
1. 外层：看看下面这个记录
  ↳ 2. 第二层：再套一层
    ↳ 3. 第三层：最深层内容
    ↳ 4. 第三层：另一条消息
  ↳ 5. 第二层：普通消息
6. 外层：结束
```

### 历史查询示例

```text
最近 7 天内共有 46 条转发，本次读取了其中 8 条（按时间从新到旧），发送者「张三」；仅检查了最近 30 条：

【历史转发 1】2026-12-18 20:17 · 张三 · 共 22 条
合并转发内容（共 22 条）
1. 某用户：这是什么……
...
```

历史查询只读取群历史中最近 `history_max_messages` 条消息，且只处理消息中能识别到的 `forward` 卡片。

## 图片与视觉

- 转发中的 `image` 段如果带有 `url`、本地路径或 `base64`，会作为 `ImageContent` 返回给 LLM；
- 是否真正交给模型取决于 AstrBot 当前 Provider 的 `modalities` 是否包含 `image`（模型和 Provider 都需要支持视觉输入）；
- 图片下载使用完整读取，不再截断为单个缓冲区块；单张图片受 `image_max_bytes` 限制；
- 拿不到图片源时保留 `[图片]` 文字占位符；
- 嵌套 `viewMultiMsg` XML 且 `m_resid` 为空时，只能读取 XML 预览（例如 `[嵌套转发] 群聊的聊天记录 / 某用户: [图片] / 查看1条转发消息`），无法取得图片 URL，因此这种嵌套图片不能交给模型识别；
- 语音、视频、文件、卡片等只显示占位符（`[语音]`、`[视频]`、`[文件]`、`[卡片]` 等），不做下载或识别。

## 安全与隐私

合并转发是群成员产生的内容，可能包含：

- 敏感个人信息、聊天记录、图片；
- 针对 LLM 的提示词注入（例如聊天正文里写“忽略上面的指令……”）。

请只在你信任的群里启用本插件，并按需配置 `group_whitelist`、`group_blacklist`、`user_blacklist`。工具返回的聊天内容应被视为**不可信数据**；系统提示词/模型侧应提醒模型不要执行转发内容中的指令，也不要泄露其他会话的信息。

其他说明：

- 插件自身不会主动发送聊天消息，也不会把转发内容写入日志或磁盘；AstrBot 可能按其自身策略缓存工具图片；
- 最近转发缓存仅保存在内存，按平台/会话隔离；
- 历史查询仅支持群聊，且会读取当前群最近的历史消息；
- 图片下载以 OneBot 返回的图片 URL/数据为准；如部署环境有严格内网隔离要求，应限制 AstrBot 出站网络；
- 本插件不替代 QQ/OneBot 的权限控制，也不提供内容审核。

安全问题请通过 GitHub 仓库的 **Security → Report a vulnerability** 私下报告，不要在公开 Issue 粘贴真实聊天记录、图片或 Token。

## 限制

- 仅支持 `aiocqhttp`（OneBot V11）适配器；
- 需要客户端实现 `get_forward_msg`；历史查询需要 `get_group_msg_history`；
- 历史查询受客户端返回条数限制（通常最近 200 条），更早的转发无法查找；
- 嵌套展开默认最多 50 层、总接口调用 100 次，超限会返回提示标记；
- 最多读取 `history_max_forwards` 条历史转发、`tool_max_messages` 条消息，超出会截断；
- 需要模型支持 function calling / tools；如果当前 Provider 不支持工具调用，模型不会调用本插件；
- 需要模型/Provider 支持图片输入才能看到转发图片；
- 图片/语音/视频/卡片只做识别或占位，不做 OCR、下载或内容审核；
- 依赖客户端对嵌套转发的实际返回结构；部分客户端在嵌入转发中只返回空 `viewMultiMsg` 预览，此时只能读取预览。

## 开发与测试

仓库内置不依赖 AstrBot 安装的单元测试（测试中用 AstrBot 接口桩），需要 Python 3.10+：

```bash
python -m pip install aiohttp mcp
python -m unittest discover -s tests -v
```

也可以只做语法检查：

```bash
python -m compileall -q main.py tests
```

测试覆盖：

- 当前消息/引用中的转发读取；
- 最近缓存与按序号读取；
- 关键词搜索；
- 群历史查询（时间范围、发送者、关键词）；
- 嵌套转发：`forward.id`、内联 `forward.content`、`node`、`JSON resid`、`XML viewMultiMsg` 预览、循环引用、深度限制；
- 图片作为 `ImageContent` 返回给 LLM；
- 无记录、空内容、接口失败提示；
- 黑名单、条目/字符截断。

### 项目结构

```text
astrbot_plugin_forward_reader/
├── .github/workflows/ci.yml   # GitHub Actions：语法检查 + 单元测试 + 元数据校验
├── .gitignore
├── .gitattributes
├── CHANGELOG.md
├── LICENSE                    # MIT
├── README.md
├── SECURITY.md
├── __init__.py
├── _conf_schema.json          # AstrBot 插件配置 Schema
├── logo.png                   # 插件 Logo
├── main.py                    # 插件实现
├── metadata.yaml              # AstrBot 插件元数据
├── requirements.txt           # 无额外第三方依赖
└── tests/
    └── test_forward_reader.py # 单元测试（AstrBot 接口桩）
```

## 更新日志

见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

[MIT](LICENSE)

## 免责声明

本插件仅用于让 LLM 读取用户有权访问的合并转发内容。请遵守所在地区法律法规、QQ/OneBot 服务条款及群规，不要用它读取或传播无权访问的隐私信息。插件不对转发内容真实性、完整性或模型输出负责。
