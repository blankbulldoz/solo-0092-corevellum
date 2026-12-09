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

## 离线逐条读取契约

归档工具在 HTTP 之外复用同一套读取规则。`corevellum.reader.RecordReader` 是网页 `audit` 与离线工具共用的逐条编排：卷首版本/岩芯名、每条记录的结构/CRC/两代解码/深度顺序、卷尾目录与恰好 EOF 的封卷判断全部仍由 `header`、`frames`、`catalog` 等原职责模块执行，`audit()` 只是该契约在整块字节上的一个适配器，HTTP 响应形状保持不变。

三种消费姿态：

```python
from corevellum.reader import RecordReader

# 1) 完整读面：等价于 POST /audit 的结论（诊断收在 reader.issue）
reader = RecordReader.for_bytes(volume_bytes).run_all()
reader.complete            # 仅当目录绑定成功且卷末恰好结束
reader.frames              # 已核实前缀：VerifiedFrame 元组

# 2) 逐条消费：每条都是多重职责共同确认后的记录
with RecordReader.for_path("scan.crvl") as reader:
    reader.read_header()
    for frame in reader.records():
        frame.number, frame.row.depth, frame.row.count, frame.row.samples
    reader.seal()          # 目录与卷末核实；整卷交付只看这一步

# 3) 只读第一条：源此刻只提供卷首加第一条帧的字节也能成功，
#    不会预取后续记录或目录；消费方拿到第一条即可结束
with RecordReader.for_source(binary_source) as reader:
    first = reader.first_record()
```

`PullCursor` 适配任意带 `read(n)` 的源（文件、管道、分块迭代器），短读循环补齐、源提前 EOF 时给出与内存游标相同语义和偏移的 `truncated`；流式 SHA-256 与 CRC 跨度语义和整块路径一致。

命令行归档工具（标准库，不经 HTTP、不启动服务）：

```bash
python3 -m corevellum.archive verify scan.crvl [--strict]   # 与网页 audit/receipt 对应的 JSON 报告
python3 -m corevellum.archive records scan.crvl --no-samples  # JSONL：record 事件 + seal/issue 尾事件
python3 -m corevellum.archive records scan.crvl --limit 1      # 只发第一条记录后立即结束
python3 -m corevellum.archive first scan.crvl                   # 只输出第一条已核实记录
cat scan.crvl | python3 -m corevellum.archive verify -           # 路径 - 表示标准输入
```

`verify` 对结构可处理但截断的卷仍输出报告且退出 0（`complete=false` 与首处问题在 JSON 内，和网页 200 语义一致）；加 `--strict` 时未封卷退出码为 2。

## 契约核对与性能

```bash
python3 -m corevellum.contract_check
```

该命令临时启动真实 HTTP 服务并以子进程调用归档 CLI，用三种样卷交叉核对离线读面与现有复核、选读、转码：

- 整卷 `sealed`（3 条记录、目录偏移 153、可交付）；
- 末条记录未收齐的 `short`（末条 CRC 缺 2 字节：核实 2 条，首问题 `truncated@149 row 2`）；
- 只到最后一条完整记录为止的 113 字节前缀（核实同样 2 条，首问题 `truncated@113 row 2`）。

两边的已核实记录清单（编号、深度区间、点数、编码、字节坐标、样点摘要）、首处问题（code/offset/row）、`volume_id`/`readings_id` 与最终交付判断逐项对应；离线契约对象直接接入现有 `preview` 与 `convert`，整卷转码字节与 HTTP 完全相同。脚本还验证增量管道源只供第一条前缀时 `first_record` 立即返回、同一服务在短读之后处理完整卷（含 96 条长测线）仍可选读和转码，并连续 7 次经现有网页接口复核 `transect`、报告端到端中位数（阈值 150 ms，本机约 3 ms）。

## 验证

```bash
python3 -m compileall -q corevellum
python3 -m corevellum.rehearse all
python3 -m corevellum.contract_check
```

第二条命令会临时启动独立服务，通过 HTTP 执行十个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`receipt`、`coverage`、`encode`、`example` 或 `desk`。第三条命令核对离线/网页共用契约与性能阈值。本基线的自动化测试暂缓。
