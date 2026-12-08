# 岩页 · Corevellum

供岩芯扫描归档人员使用的 HTML + Python 复核工作台。上传 `.crvl` 扫描卷，检查深度覆盖、记录边界与首个损坏位置，并下载交接凭单或整卷转码结果。

## 启动

需要 Python 3.11 或更新版本。服务使用标准库。进入项目目录，运行：

```bash
python3 -m corevellum.server --port 8092
```

浏览器打开 `http://127.0.0.1:8092/`。默认显示当前格式标准卷。选择「末条记录截断」可以查看可核实前缀如何与整卷交接状态分开。通过「从扫描行制卷」输入自己的 JSON。服务仅侦听回环地址，卷内容由本次请求持有，响应结束后释放。

页面下方的「两班同芯卷 · 合卷交接」可分别选择两个班次的 `.crvl` 卷，先出合卷台账再下载合卷附件；三个演练按钮分别复现题述正常合卷、右卷第二样点 `3→33` 的深度 12 冲突（只报冲突、不给附件）和右卷换成未封卷短卷（停止交付）。

## HTTP 接口

共同路径为 `/corevellum/api/`。卷上传使用原始字节，`write`、`compare`、`merge` 和 `merge-plan` 使用 UTF-8 JSON。未知查询字段会被忽略。诊断偏移及记录号都从零开始。

| 请求 | 输入和结果 |
| --- | --- |
| `GET examples` | 可加载样卷名称与标签 |
| `GET example?name=historic` | 确定性卷字节。另有 `sealed`、`short`、`transect`、`transect-old` |
| `POST audit` | 卷 → 记录目录、深度覆盖、核验凭单 |
| `POST preview?row=0&start=0&count=3` | 卷 → 已核实记录内的选读点和字节坐标 |
| `POST receipt` | 卷 → 可下载 JSON 核验凭单 |
| `POST compare` | `{"left":"卷Base64","right":"卷Base64"}` → 同深度起点对照 |
| `POST merge-plan` | 同形两卷 → 位置级合卷台账：交叠一致深度去重、两侧独有覆盖与空档区间、逐深度冲突清单 |
| `POST merge?version=2&encoding=plain` | 同形两卷 → 双侧同芯且整卷封卷、无深度冲突时返回可再核验的合卷 `.crvl` 附件；冲突返回 422 `merge_conflict`（`error.details.conflict_depths` 交待冲突深度且无附件），一侧未封卷返回 422 `incomplete_volume`（`details.side` 指明侧别），异芯返回 422 `different_core` |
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

第二条命令会临时启动独立服务，通过 HTTP 执行十一个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`merge`、`receipt`、`coverage`、`encode`、`example` 或 `desk`。其中 `merge` 精确复现两班交接场景：左卷深度 10 的 `[1,2,3]` 与深度 15 的 `[7,8]`、右卷深度 11 的 `[2,3,4]` 与深度 18 的 `[9]`，验收交叠深度 11/12 一致去重、空档 14 与 17 保留、成品七点评审为 `[1,2,3,4] / [7,8] / [9]`；变异右卷第二样点为 33 时断言 422 `merge_conflict` 且冲突深度为 12、无附件；未封卷侧断言 422 `incomplete_volume`；冲突与可合卷请求并发两轮时正常附件字节不变；并对 `transect` 与 `transect-old` 两代长测线连续 5 次「合卷 + 复核」计时，断言中位数不超过 800 毫秒且成品复算为同一规范测线。本基线的自动化测试暂缓。
