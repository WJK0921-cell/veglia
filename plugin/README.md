# Veglia — AI 侧插件（MCP）

把 `server/peek.py` 的三个动作封装成 MCP 工具，任何支持 MCP 的 AI 客户端
（Claude Code、Trae、Claude Desktop 等）都能直接调用，不用再敲命令行。

| 工具 | 等价 CLI | 作用 |
|---|---|---|
| `veglia_activity` | `peek.py` | 最近 2 小时前台应用，不截图 |
| `veglia_screen` | `peek.py screen` | 敲一下手机，让手机截图并上传 |
| `veglia_summon` | `peek.py summon` | 把 AI 所在的 App 拉到手机前台 |

## 配置

复制 `.env.example` 为 `plugin/.env`，填两个值（与服务器一致）：

```bash
VEGLIA_URL=https://your-domain        # 不带结尾斜杠
VEGLIA_TOKEN=与 server/.env 相同的值
```

也可以用环境变量代替 `.env`。

## 在 Claude Code 中使用（推荐）

本目录就是一个 Claude Code 插件，含 `.claude-plugin/plugin.json` 和 `.mcp.json`：

```bash
claude plugin add /path/to/veglia/plugin
```

或者不装插件，直接把 MCP server 加到项目：

```bash
claude mcp add veglia -- python3 /path/to/veglia/plugin/veglia_mcp.py
```

## 其他 MCP 客户端

在客户端的 MCP 配置里加一个 stdio server：

```json
{
  "mcpServers": {
    "veglia": {
      "command": "python3",
      "args": ["/path/to/veglia/plugin/veglia_mcp.py"],
      "env": { "VEGLIA_URL": "https://your-domain", "VEGLIA_TOKEN": "your-token" }
    }
  }
}
```

## 自检

不需要服务器也能确认协议正常：

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | python3 veglia_mcp.py
```

应输出两份 JSON-RPC 响应，第二份包含三个工具定义。
