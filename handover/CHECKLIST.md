# Corevellum 交接清单（接收方逐一复核用）

生成时间（UTC）：2026-12-09T00:17:22+00:00　清单模式：`corevellum-handover-manifest/1`

复核命令（经仓库既有归档入口，预算 10 秒）：

```bash
python3 handover/verify_handover.py
# 或： bash handover/verify_handover.sh
```

## 七份输入总表

| 序号 | 卷身份（文件 / 原卷 volume_id 前 16） | 岩芯 | 版本·编码 | 记录(已核/声明) | 读数身份 readings_id 前 12 | 入口裁决 | 交付决定 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `volumes/batch-short-line/01-QV-17-historic-v1-plain.crvl`<br>`6deed799067b74de…` | QV-17 | v1·plain | 3/3 | `a165b48029ca…` | 完整 | ✅ 交付 |
| 2 | `volumes/batch-short-line/02-QV-17-sealed-v2-compressed.crvl`<br>`8a2ae0a0e3bea91f…` | QV-17 | v2·compressed | 3/3 | `a165b48029ca…` | 完整 | ✅ 交付 |
| 3 | `volumes/batch-short-line/03-QV-17-short-truncated-v2.crvl`<br>`d6abbcfd7df4791a…` | QV-17 | v2·compressed | 2/3 | `ae067a8899f9…` | 截断 truncated@row2 | ⛔ 暂缓 |
| 4 | `volumes/batch-long-line/04-QV-17-transect-v2-compressed.crvl`<br>`efeeb9db825f1a0c…` | QV-17 | v2·compressed | 96/96 | `c87aa571d05e…` | 完整 | ✅ 交付 |
| 5 | `volumes/batch-long-line/05-QV-17-transect-old-v1-plain.crvl`<br>`f4bc5fcbddc8eb5b…` | QV-17 | v1·plain | 96/96 | `c87aa571d05e…` | 完整 | ✅ 交付 |
| 6 | `volumes/independent-qv18/06-QV-18-d12-7-8-9-v2-compressed.crvl`<br>`285f7cbb548f8d67…` | QV-18 | v2·compressed | 1/1 | `cccd46cff144…` | 完整 | ✅ 交付 |
| 7 | `volumes/batch-short-line/07-QV-17-supplement-d12-99-1-2-v2-compressed.crvl`<br>`081afb815710a673…` | QV-17 | v2·compressed | 1/1 | `911e61b83f16…` | 完整 | ⛔ 暂缓 |

## 分批归线

### B1-SHORT-QV17 — 短测线分批 · QV-17 三行短测线（深度 12 / 44 / 160）

- 测线编号：`LINE-QV17-SHORT`
- 批次状态：`paired_generations_delivered__truncated_copy_and_disputed_supplement_held`
- 成员清单序号：[1, 2, 3, 7]；交付：[1, 2]；暂缓：[3, 7]
- 归线依据：同芯（QV-17）同读数（readings_id 相同）的两代表示归为同一条测线：01 旧代 + 02 当前代；各自保留原卷 volume_id 与交付版本。
- 取舍凭据：末条截断资料（03）保留已核实范围；补件（07）标出首个实测冲突后仍有争议，且 03 仍截断 → 03 与 07 两者均暂缓交付。

### B2-LONG-QV17 — 长测线分批 · QV-17 96 行 transect 长测线

- 测线编号：`LINE-QV17-LONG`
- 批次状态：`delivered`
- 成员清单序号：[4, 5]；交付：[4, 5]；暂缓：无
- 归线依据：04 transect（v2/compressed）与 05 transect-old（v1/plain）同芯同 96 行读数，readings_id 相同，HTTP compare 96 行全部 same，归为同一条长测线的两代表示。
- 取舍凭据：无截断、无冲突，两代原卷均整卷核验完整，正常交付。

### B3-QV18-STANDALONE — 独立交付 · QV-18 三点卷（深度 12 起 [7,8,9]）

- 测线编号：`LINE-QV18-STANDALONE`
- 批次状态：`delivered`
- 成员清单序号：[6]；交付：[6]；暂缓：无
- 归线依据：岩芯 QV-18 与 QV-17 测线不同芯，按任务要求独立成批、独立交付。
- 取舍凭据：新制卷整卷核验完整（1 行 3 点），无对照争议，独立交付。

## 首个实测冲突（QV-17 短测线补件核对）

- 冲突编号：`C1-QV17-SHORT-DEPTH12-FIRST-MEASURED`
- 首个冲突深度：**12**（记录起点深度 12，样点序号 0）
- 两侧值：原短测线（清单 02 / 同线 01、03）= **0**；补件（清单 07）= **99**
- 原线卷身份：`8a2ae0a0e3bea91f09c06117806d048f442f0bbbf59cc5d4ff631f9ba2b5fdd7`（row sample_id `8ddaed4c3145c740…`）
- 补件卷身份：`081afb815710a6735c56f77512574dc71705d0c50561f0c94ed06870ced626db`（row sample_id `f722ebe37e0e6760…`）
- 补件第 1、2 样点为 1、2，与原线第 1、2 样点一致；首个分歧位于第 0 样点。
- 处置：补件在首个配对深度 12 即出现实测值冲突（争议未决），且 03 short 仍 complete=false（资料仍截断）；按本次交接规则，03 截断资料与 07 争议补件两者均暂缓交付。

## 凭据索引

- 每卷凭单：`evidence/receipts/NN-*.receipt.json`（POST /receipt 原始返回）
- 每卷核验摘要：`evidence/audits/NN-*.audit.json`（POST /audit，含 coverage 与行样点摘要）
- 两代对照：`evidence/compare/`（短测线 01↔02、长测线 05↔04、冲突 07↔02、07↔03）
- 冲突样值：`evidence/conflict/`（/preview 原始返回与冲突定案 JSON）
- 截断血缘：`evidence/lineage/short-prefix-of-sealed.json`
- 制包步骤与每次入口请求：`evidence/build-report.json` 及 `HANDOVER_MANIFEST.json` 的 `build_steps`
