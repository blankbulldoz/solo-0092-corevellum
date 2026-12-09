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

第二条命令会临时启动独立服务，通过 HTTP 执行十个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`receipt`、`coverage`、`encode`、`example` 或 `desk`。

## 发布前归档兼容回归

发布前运行一套本机、确定性、可重复的兼容回归，判定两代扫描卷的读数、可信前缀与附件交付是否仍符合 `PROJECT_SPEC.md`：

```bash
bash scripts/run_compat_regression.sh        # 等价于 python3 -m corevellum.regression
```

命令只使用 Python 标准库、不访问网络；它启动**同一个**本机回环服务跑完所有阶段，任一断言不符或超过时间预算即以退出码 1 结束。默认在进程内启动与 `corevellum.rehearse` 相同的真实 `ThreadingHTTPServer`；也可用 `--mode subprocess` 按 README 启动命令另起 `corevellum.server` 子进程，或用 `--mode external --base-url http://127.0.0.1:8092` 对接已运行的服务。`--budget-seconds` 默认 10 秒，计时从服务就绪后开始。

期望值由独立预言机 `corevellum/regression/oracle.py` 产生：它不导入被测实现，只按 `PROJECT_SPEC.md` 的字节布局表和已公布的已知扫描内容（三行小样数据；长测线种子 1907 的可复算伪随机规则）自行封卷、解析并模拟前缀裁决。运行 `python3 -m corevellum.regression.oracle` 可打印完整期望清单（四卷 SHA-256、`readings_id`、选读锚点、前缀裁决分布）供外部复核。

覆盖内容：

1. **物理身份与独立重建**：经 `GET example` 取得 `historic`（旧版 v1/原样，400 B）、`sealed`（当前版 v2/zlib，191 B）、`transect-old`（789237 B）、`transect`（267411 B），与预言机按公开格式重建的字节逐字节一致；每卷 `volume_id` 等于上传对象 SHA-256，两代对应卷 `readings_id` 相同而卷字节身份不同。
2. **两份小样卷 100% 严格字节前缀**：对 `historic` 与 `sealed` 的每个字节边界 `k=0..N`（共 401+192=593 个前缀，含空卷首与完整卷末）各发一次真实 `audit` 与 `convert`，逐项比对当时可发布记录范围、首处诊断（code/offset/row）、凭单身份字段、记录投影与覆盖区间，以及转码门控（`k<N` 一律 422 `incomplete_volume` 且无附件；仅 `k=N` 成功并逐字节复刻对应代卷）。每条前缀留痕于 `regression-out/prefix-ledger.jsonl`。
3. **末条齐全、目录缺失**：在 `k=目录起点`（historic@362、sealed@153）专项验证末条记录选读成功（样值、绝对深度坐标、`byte_span`、`volume_id` 正确）、越界行返回 422 `unverified_row`，而转码仍返回 422 且无 `Content-Disposition`，凭单 `complete=false`。
4. **两代整卷已知样点与坐标**：对 `transect`/`transect-old` 的 14 个锚点（首行伪随机头/尾、固定值行、第三条随机行、末行尾部深度 393708 行界，以及小样经典窗口 29..31）在两代卷上分别选读，样值与坐标均等于独立复算值；双向 `compare` 均为 96 行 `same`；四个方向的换版转码附件与对应代样卷逐字节一致；完整卷请求旧版+压缩目标返回 422 `encoding` 且不发附件。
5. **同一服务交替复核**：连续 6 轮交替发送两类截断卷（`short`＝sealed 末记录 CRC 缺 2 字节的 151 B；sealed@目录前的 153 B 无目录前缀）与合法整卷（每轮重新经 `GET example` 加载，审计→选读→转码→附件复验）；随后对四份合法卷逐一恢复确认，并做 4 并发整卷审计（等于接纳槽上限）验证无 503 滞留，并发后截断卷与整卷请求行为不变。

参考机（Python 3.11 / 标准库）上服务就绪后的检查阶段约 0.6–0.9 秒，远低于 10 秒预算。产物写入 `regression-out/`（已被 `.gitignore` 忽略）：`compat-regression-report.json` 含逐阶段结果、计时、计数、期望清单与失败明细，`prefix-ledger.jsonl` 含 593 条前缀的期望/实际对照。套件自身曾用删除 `convert` 完整性门禁的变异验证：变异后立即 FAIL（593 前缀仅 2 个完整边界匹配，退出码 1）。

基线演练 `python3 -m corevellum.rehearse all` 仍是十个生产工作流的快速冒烟；本回归是发布前的兼容门禁。
