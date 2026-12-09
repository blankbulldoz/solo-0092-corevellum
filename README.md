# 岩页 · Corevellum

供岩芯扫描归档人员使用的 HTML + Python 复核工作台。上传 `.crvl` 扫描卷，检查深度覆盖、记录边界与首个损坏位置，并下载交接凭单或整卷转码结果。

## 启动

需要 Python 3.11 或更新版本。服务使用标准库。进入项目目录，运行：

```bash
python3 -m corevellum.server --port 8092
```

浏览器打开 `http://127.0.0.1:8092/`。默认显示当前格式标准卷。选择「末条记录截断」可以查看可核实前缀如何与整卷交接状态分开。通过「从扫描行制卷」输入自己的 JSON。服务仅侦听回环地址，卷内容由本次请求持有，响应结束后释放。

## HTTP 接口

共同路径为 `/corevellum/api/`。卷上传使用原始字节，`write` 和 `compare` 使用 UTF-8 JSON。未知查询字段会被忽略。诊断偏移及记录号都从零开始。

| 请求 | 输入和结果 |
| --- | --- |
| `GET examples` | 可加载样卷名称与标签 |
| `GET example?name=historic` | 确定性卷字节。另有 `sealed`、`short`、`transect`、`transect-old` |
| `POST audit` | 卷 → 记录目录、深度覆盖、核验凭单 |
| `POST preview?row=0&start=0&count=3` | 卷 → 已核实记录内的选读点和字节坐标 |
| `POST receipt` | 卷 → 可下载 JSON 核验凭单 |
| `POST compare` | `{"left":"卷Base64","right":"卷Base64"}` → 同深度起点对照 |
| `POST convert?version=2&encoding=compressed` | 已通过核验的卷 → 指定格式的成品 |
| `POST write` | 岩芯名、输出代际、编码与扫描行 → 新卷 |
| `POST relay/upload?session=<id>&offset=<n>` | 按字节偏移续传片段 → 本次会话的可信前缀进度 |
| `GET relay/progress?session=<id>` | 续传会话 → 已收字节、已核实记录与交付状态 |
| `GET relay/receipt?session=<id>` | 续传会话 → 与一次性上传一致的核验凭单（完整后可取） |
| `GET relay/convert?session=<id>&version=2&encoding=compressed` | 完整续传卷 → 指定格式成品 |
| `GET relay/close?session=<id>` | 结束并释放续传会话 |

续传会话以 `session` 标识（字母、数字、连字符、下划线），片段用绝对字节 `offset` 寻址，可以落在记录或目录中间。服务端只发布经核验的连续记录前缀；原样重投已收字节返回 `duplicate=true` 且不重复推进；重传字节与已收内容冲突返回 422 `byte_conflict`，偏移不连续或超出卷上限返回 422 `relay_offset`，已封存卷拒绝追加。会话槽满返回 503 `busy`。

制卷输入示例：

```json
{"core":"QV-17","version":2,"encoding":"compressed","rows":[{"depth":12,"samples":[0,4096,65535]}]}
```

精确的卷结构、上限和错误语义见 `PROJECT_SPEC.md`。`transect` 和 `transect-old` 各含 96 条记录，每条 4096 点。每三条中一条使用可复算的伪随机强度，其他条使用固定值。两者来自同一测线。`historic`、`sealed` 也彼此对应。

## 验证

```bash
python3 -m compileall -q corevellum
python3 -m corevellum.rehearse all
```

第二条命令会临时启动独立服务，通过 HTTP 执行十一个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`receipt`、`coverage`、`encode`、`example`、`desk` 或 `relay`。本基线的自动化测试暂缓。`relay` 工作流把长测线样卷切成 32 段续传、夹 5 次原样重投，并验证两卷并发时其中一卷的冲突不会影响另一卷完成交付。
