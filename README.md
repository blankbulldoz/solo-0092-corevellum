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
| `POST bins?start=100&end=176&width=10` | 卷 → 绝对深度分档报告：每档边界、实际档宽、核实样点数、最小/最大强度、已知空档与待核实深度点及覆盖状态；`&format=csv` 返回逐档 CSV 下载件；`GET bins?name=transect&...` 可直接对内置样卷出报告 |
| `POST receipt` | 卷 → 可下载 JSON 核验凭单 |
| `POST compare` | `{"left":"卷Base64","right":"卷Base64"}` → 同深度起点对照 |
| `POST convert?version=2&encoding=compressed` | 已通过核验的卷 → 指定格式的成品 |
| `POST write` | 岩芯名、输出代际、编码与扫描行 → 新卷 |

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

第二条命令会临时启动独立服务，通过 HTTP 执行十一个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`receipt`、`coverage`、`bins`、`encode`、`example` 或 `desk`。本基线的自动化测试暂缓。

`bins` 工作流按交接验收口径断言：`sealed`（当前整卷）与 `short`（末条记录截断）在 `[100, 176)`、档宽 10 下的八档边界与逐档计数/极值；零值、跨越两种覆盖状态的档（整卷为已读+已知空档，短卷为已读+待核实）和末档 `[170, 176)` 实际宽度 6 均精确表达；两份 CSV 导出各自绑定原卷 `volume_id` 且互不串数据。随后对长测线 `transect` 的 `[17, 393708)` 按 32 点一档连续发起 5 次真实 HTTP 请求，断言 12303 档、393216 个已核实样点、475 个空档点、0 个待核实点，且五次端到端耗时中位数不超过 500 毫秒。浏览器在「深度分档交接」面板可填写范围与档宽、预览分档表并导出 JSON/CSV。
