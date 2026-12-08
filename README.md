# 岩页 · Corevellum

供岩芯扫描归档人员使用的 HTML + Python 复核工作台。上传 `.crvl` 扫描卷，检查深度覆盖、记录边界与首个损坏位置，并下载交接凭单或整卷转码结果。

## 启动

需要 Python 3.11 或更新版本。服务使用标准库。进入项目目录，运行：

```bash
python3 -m corevellum.server --port 8092
```

浏览器打开 `http://127.0.0.1:8092/`。默认显示当前格式标准卷。选择「末条记录截断」可以查看可核实前缀如何与整卷交接状态分开。通过「从扫描行制卷」输入自己的 JSON。收件时把寄件方随包提供的复核凭单放进「复核交接」区的「随包复核凭单」，工作台会当场给出可保存的核对结论。服务仅侦听回环地址，卷内容由本次请求持有，响应结束后释放。

## HTTP 接口

共同路径为 `/corevellum/api/`。卷上传使用原始字节，`write` 和 `compare` 使用 UTF-8 JSON。未知查询字段会被忽略。诊断偏移及记录号都从零开始。

| 请求 | 输入和结果 |
| --- | --- |
| `GET examples` | 可加载样卷名称与标签 |
| `GET example?name=historic` | 确定性卷字节。另有 `sealed`、`altered`、`short`、`transect`、`transect-old` |
| `POST audit` | 卷 → 记录目录、深度覆盖、核验凭单 |
| `POST preview?row=0&start=0&count=3` | 卷 → 已核实记录内的选读点和字节坐标 |
| `POST receipt` | 卷 → 可下载 JSON 核验凭单 |
| `POST compare` | `{"left":"卷Base64","right":"卷Base64"}` → 同深度起点对照 |
| `POST reconcile` | `{"volume":"卷Base64","receipt":{…寄件凭单…}}` → 收件核对结论及所用身份事实 |
| `POST convert?version=2&encoding=compressed` | 已通过核验的卷 → 指定格式的成品 |
| `POST write` | 岩芯名、输出代际、编码与扫描行 → 新卷 |

`reconcile` 用旧版整卷的凭单分别核对原卷、当前整卷和同芯测值已变的完整卷，结论依次为原封原字节、相同读数的另一种表示和读数不相符，并逐项列出卷字节身份、读数身份、岩芯名、格式代际与字节数。只需收件卷本体完整、凭单完整且身份字段齐全时结论才可作为交付凭据；收件卷截断、凭单本身来自截断卷或凭单缺少身份字段时，结论如实标为不可确认，`delivery_confirmed` 为 `false`，仍保留全部身份事实供复核。结论本身可直接保存为 JSON 附件。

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

第二条命令会临时启动独立服务，通过 HTTP 执行十一个工作流并输出每个请求的结果和耗时。可把 `all` 换成 `write`、`audit`、`window`、`convert`、`compare`、`receipt`、`reconcile`、`coverage`、`encode`、`example` 或 `desk`。本基线的自动化测试暂缓。
