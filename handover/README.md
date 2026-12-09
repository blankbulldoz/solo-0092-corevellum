# Corevellum 岩芯介质交接包 · 现场交接说明

- 任务分支：`task/r010-run-4358eq47`（run-4358eq47）
- 交接日期：2026-12-08（UTC，见 `HANDOVER_MANIFEST.json` 的 `generated_at_utc`）
- 数据面：仓库既有 **Corevellum 岩芯扫描卷归档工作台**（Python 标准库，无第三方依赖）
- 本次输入：**7 份，全部可对账** —— 5 份内置样卷（`historic`、`sealed`、`short`、`transect`、`transect-old`）＋ 经归档入口「从扫描行制卷」新制的 2 份三点卷（QV-18 `[7,8,9]`、QV-17 `[99,1,2]`，均自深度 12 起）。

## 一、交接结论（速览）

| 清单 | 卷 | 岩芯 / 测线批次 | 代际与交付版本 | 入口裁决 | 决定 |
| --- | --- | --- | --- | --- | --- |
| 01 | `01-QV-17-historic-v1-plain.crvl` | QV-17 · 短测线 `LINE-QV17-SHORT` | CRVL **v1 / plain** 旧代原卷 | 完整，3/3 行，146 点 | ✅ **交付** |
| 02 | `02-QV-17-sealed-v2-compressed.crvl` | QV-17 · 短测线 `LINE-QV17-SHORT` | CRVL **v2 / compressed** 当前代原卷 | 完整，3/3 行，146 点 | ✅ **交付** |
| 03 | `03-QV-17-short-truncated-v2.crvl` | QV-17 · 短测线（末条截断件） | CRVL v2 / compressed 截断字节 | **不完整**：2/3 行，首错 `truncated @row2 offset149` | ⛔ **暂缓交付**（保留已核实范围） |
| 04 | `04-QV-17-transect-v2-compressed.crvl` | QV-17 · 长测线 `LINE-QV17-LONG` | CRVL **v2 / compressed** 当前代原卷 | 完整，96/96 行，393216 点 | ✅ **交付** |
| 05 | `05-QV-17-transect-old-v1-plain.crvl` | QV-17 · 长测线 `LINE-QV17-LONG` | CRVL **v1 / plain** 旧代原卷 | 完整，96/96 行，393216 点 | ✅ **交付** |
| 06 | `06-QV-18-d12-7-8-9-v2-compressed.crvl` | **QV-18** · 独立批 `B3-QV18-STANDALONE` | CRVL v2 / compressed 新制交付卷 | 完整，1/1 行，3 点 | ✅ **独立交付** |
| 07 | `07-QV-17-supplement-d12-99-1-2-v2-compressed.crvl` | QV-17 · 短测线补件 | CRVL v2 / compressed 新制补件 | 卷本身完整，1/1 行，3 点 | ⛔ **暂缓交付**（深度 12 实测冲突有争议） |

**分批原则**：短测线（B1）与长测线（B2）分批交接；每批把**同芯同读数的两代表示归到同一条测线**——短测线 01↔02、长测线 05↔04 的 `readings_id` 分别相同、HTTP 对照逐行 `same`，但各自的原卷 `volume_id`（整卷 SHA-256）与交付版本（v1/plain 与 v2/compressed）独立保留。QV-18（06）与 QV-17 异芯，经入口 `/compare` 验证返回 `422 different_core`，故独立成批交付。

**暂缓规则的执行**：03 末条仍截断（`complete=false`），07 补件在深度 12 与原短测线发生首个实测冲突（争议未决）。按任务规则「补件有争议或资料仍截断时，两者均暂缓交付」，**03 与 07 一并封存暂缓**；01、02、04、05、06 共 5 份正常交付。

## 二、接收方在 10 秒内逐一复核（推荐）

在仓库根目录 `/workspace` 执行（仅用 Python 标准库）：

```bash
python3 handover/verify_handover.py
# 或： bash handover/verify_handover.sh
```

脚本使用的就是仓库**同一本机已有的归档入口**：默认连接 `http://127.0.0.1:8092` 上的 `python3 -m corevellum.server`；若入口未运行，脚本会以同一模块临时启动回环服务、复核结束后自动回收。也可以先自行启动入口再复核：

```bash
python3 -m corevellum.server --port 8092      # 另开终端，保持运行
python3 handover/verify_handover.py           # 自动复用已运行入口
```

实测本次包复核 **71 项检查全部 PASS，清单复核耗时约 0.11 秒**（含入口就绪约 0.16 秒，远低于 10 秒预算）。脚本对每份卷执行：

1. 卷文件 SHA-256 与字节数 == `HANDOVER_MANIFEST.json` 中的 `volume_id` / `byte_count`（原卷字节身份）；
2. 经 `POST /corevellum/api/receipt`、`/audit` 复核岩芯名、CRVL 代际、声明/已核行数、`readings_id`、`complete` 与首处诊断，逐字段比对清单，并与 `evidence/` 下存档凭单/核验 JSON 做全等比对；
3. 五份内置卷经 `GET /corevellum/api/example?name=<name>` 取回规范字节，与包内文件**逐字节一致**（原卷身份可回溯到样卷目录）；
4. 两代归线对的 `readings_id` 相同、`volume_id` 与版本不同，且 `/compare` 实时结果与存档对照证据一致（短线 3 行、长线 96 行全 `same`）；
5. 深度 12 冲突经 `/compare`（`changed`）与 `/preview`（两侧样值）复现；
6. 交付/暂缓集合与入口事实、交接规则一致；
7. QV-18↔QV-17 异芯对照返回 `422 different_core`。

任一不符脚本以退出码 1 报出具体项（已用单字节篡改副本验证过检出能力）；`--json` 输出机器可读结果；`--no-auto-start` 可强制只连接已运行入口。

## 三、浏览器工作台人工复核（同一入口）

1. `python3 -m corevellum.server --port 8092`，浏览器打开 <http://127.0.0.1:8092/>；
2. 内置五卷可直接在样卷列表选择（`historic`/`sealed`/`short`/`transect`/`transect-old`），界面显示深度覆盖、选读窗与凭单；
3. 包内 7 个 `.crvl` 文件可用上传/导入入口逐一载入，或用「对照」分别载入两份卷；
4. 关键人工看点：
   - 载入 `short`：覆盖只到深度 **108**（深度 12 行 32 点与深度 44 行 64 点邻接合并为 `[12,108)`），其后标为未知；第三条（深度 160）不可选读，凭单明确不可转码；
   - 对照 `sealed` 与 `historic`：三行全部一致、字节身份不同；
   - 对照 `transect` 与 `transect-old`：96 行全部一致；
   - 对照 `07-QV-17-supplement…` 与 `sealed`：深度 12 行为 `changed`，首样点即 99 对 0。

## 四、首个实测冲突定案（QV-17 短测线补件核对）

- 冲突编号：`C1-QV17-SHORT-DEPTH12-FIRST-MEASURED`（完整定案：`evidence/conflict/qv17-first-conflict-depth12.json`）
- **首个实测冲突深度：12**（补件与原线首行都声明自深度 12 起；按记录内零基样点对位，分歧在样点序号 0，即该记录第 0 样点）。
- **两侧值**：
  - 原短测线侧（清单 02 `sealed`，同读数亦见于 01 `historic` 与 03 `short` 的已核前缀）：深度 12 行为 `[0,1,2,…,31]`，冲突点值 **0**；
  - 补件侧（清单 07，新制 QV-17）：深度 12 行为 `[99,1,2]`，冲突点值 **99**。
  - 补件第 1、2 样点 `1、2` 与原线第 1、2 样点恰好相同，**首个分歧在第 0 样点**，故冲突判定不依赖后续样点。
- **两侧卷身份（整卷 SHA-256 / volume_id）**：
  - 原线当前代 `02-QV-17-sealed-v2-compressed.crvl`：
    `8a2ae0a0e3bea91f09c06117806d048f442f0bbbf59cc5d4ff631f9ba2b5fdd7`
    （深度 12 规范行 `sample_id=8ddaed4c3145c740d216bc4597d5c78cdb33460e1539a147c78f4c5ec1e4d5e8`；旧代 01 与截断件 03 的同一已核行同此 `sample_id`）
  - 补件 `07-QV-17-supplement-d12-99-1-2-v2-compressed.crvl`：
    `081afb815710a6735c56f77512574dc71705d0c50561f0c94ed06870ced626db`
    （深度 12 行 `sample_id=f722ebe37e0e6760464b91da3ce2b001b20b871d1d553ed7b91fdca11066415b`）
- 入口原始证据：`evidence/compare/conflict.depth12.supplement07-left-vs-sealed02-right.json`、`…supplement07-left-vs-short03-right.json`（深度 12 均 `changed`）；`evidence/conflict/preview-02-sealed-row0-0-32.json` 与 `preview-07-supplement-row0-0-3.json`（两侧样值原始返回）。

## 五、末条截断资料保留的已核实范围

- 清单 03 `short` 是内置样卷 `short` 的规范字节（151 字节），经入口核验：卷首与前两条记录完整成立，第三条（声明深度 160、50 点）在记录校验处短读，首处诊断 `{"code":"truncated","offset":149,"row":2}`。
- **保留范围**：记录 0（深度 12，32 点，区间 `[12,44)`）与记录 1（深度 44，64 点，区间 `[44,108)`），二者邻接合并为已核实覆盖 `[12,108)`；`coverage.observed_through=108`、`beyond_unknown=true`（108 之后含 108→160 空档与未读第三条，均不得当作已确认无记录）。
- 血缘凭据 `evidence/lineage/short-prefix-of-sealed.json`：03 的 151 字节是 02 `sealed`（191 字节）的**严格前缀**（`short_is_byte_prefix_of_sealed=true`，尾部少 40 字节＝末记录 CRC 末 2 字节＋整段卷尾目录 38 字节）；前两条记录字节与 02 完全一致。
- 因此 03 只作为「已核实前缀＋截断诊断」证据封存，**不具备整卷交付/转码许可**（入口对其 `/convert` 返回 `422 incomplete_volume`）。

## 六、凭据与资料地图

```
handover/
├── README.md                         本说明（接收方先读）
├── CHECKLIST.md                      人读核对表（含全部短身份与冲突结论，由制包脚本渲染）
├── HANDOVER_MANIFEST.json            机器可读交接清单：7 项身份/裁决/批次/决定/规则/证据路径
├── verify_handover.py                 接收方复核入口（纯标准库，经既有 HTTP 归档入口，71 项检查）
├── verify_handover.sh                上述脚本的 bash 包装
├── build_handover.py                 制包脚本（可重复运行：经同一入口取卷/制卷/取证/渲染清单）
├── volumes/                          接收方可直接载入归档入口的 7 份交付/封存卷
│   ├── batch-short-line/             短测线批次：01、02（交付）；03、07（暂缓封存）
│   ├── batch-long-line/               长测线批次：04、05（交付，两代）
│   └── independent-qv18/             QV-18 独立交付：06
└── evidence/
    ├── receipts/NN-*.receipt.json   7 份 POST /receipt 核验凭单（原卷摘要＋读数身份＋交付判断）
    ├── audits/NN-*.audit.json       7 份 POST /audit 完整摘要（coverage、行偏移、sample_id）
    ├── compare/                      4 份 /compare 原始对照（两代归线 2 份、冲突 2 份）
    ├── conflict/                     冲突定案 JSON 与 4 份 /preview 样值原始返回
    ├── preview/06-qv18-*.json         QV-18 交付卷深度 12 三点 [7,8,9] 的 /preview 原始返回
    ├── lineage/short-prefix-of-sealed.json   03 为 02 截断前缀的字节血缘证据
    └── build-report.json             制包每一步的端点、请求、状态、字节数与 SHA-256
```

## 七、暂缓项的解除条件（现场后续）

03 与 07 在以下两项都闭合前保持暂缓，复核脚本每次运行都会按入口事实重新判定：

1. **资料补全**：取回 `short` 第三条记录（深度 160 行）的完整字节与卷尾目录，使该卷 `complete=true`（或由现场出具同测线完整重扫卷替代，并重新走核验/对照）；
2. **冲突裁决**：对深度 12 首样点的 0（内置短测线两代原卷一致值）与 99（补件值）做现场复测/溯源，确认补件 `[99,1,2]` 的来源与切行依据；若补件被证实为另一切行/另一批次数据，应按 `compare` 的起始深度配对语义另立测线或更正后重新制卷，不得并入 `LINE-QV17-SHORT`。

两项闭合后，重新运行 `python3 handover/build_handover.py` 刷新证据与清单，并再次运行 `verify_handover.py` 取得全绿结论，方可把 03/07 转为交付。

## 八、复现制包（生产方）

```bash
python3 handover/build_handover.py
```

脚本以 `corevellum.server.build_server(0)` 在回环临时端口启动**同一入口模块**，依次调用 `GET /example`（取 5 份内置规范字节）、`POST /write`（按下列请求制两份新卷）、`POST /receipt`、`/audit`、`/compare`、`/preview`，落盘卷文件与全部证据并渲染 `HANDOVER_MANIFEST.json`、`CHECKLIST.md`。卷格式严格遵循 `PROJECT_SPEC.md`（小端字段、记录/目录 CRC32、SHA-256 身份），脚本可重复运行、幂等覆盖。

两份新卷的制卷请求（亦记录在清单 `production_request` 与 `evidence/build-report.json`）：

```json
{"core":"QV-18","version":2,"encoding":"compressed","rows":[{"depth":12,"samples":[7,8,9]}]}
{"core":"QV-17","version":2,"encoding":"compressed","rows":[{"depth":12,"samples":[99,1,2]}]}
```

> 说明：本交接包未改动 `corevellum/` 与 `web/` 任何基线代码；所有复核均通过仓库既有归档入口完成。基线十工作流可用 `python3 -m corevellum.rehearse all` 复跑（本次已验证全部通过）。
