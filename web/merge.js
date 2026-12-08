import {base64, by, download, fileBody, request} from './api.js';
import {errors} from './labels.js';

const API_PREFIX = '/corevellum/api/';
const LEFT_SCENARIO = [
  {depth: 10, samples: [1, 2, 3]},
  {depth: 15, samples: [7, 8]},
];
const RIGHT_SCENARIO = [
  {depth: 11, samples: [2, 3, 4]},
  {depth: 18, samples: [9]},
];
const RIGHT_CONFLICT = [
  {depth: 11, samples: [2, 33, 4]},
  {depth: 18, samples: [9]},
];

let leftBytes = null;
let rightBytes = null;
let demoLeftBytes = null;
let running = false;

function showPanel(root) {
  const box = by('merge-result');
  box.hidden = false;
  box.replaceChildren(root);
  return root;
}

function paragraph(text, kind) {
  const p = document.createElement('p');
  p.className = 'merge-message' + (kind ? ` ${kind}` : '');
  p.textContent = text;
  return p;
}

function conflictTable(conflicts) {
  const wrap = document.createElement('div');
  wrap.className = 'table-scroll compact';
  const table = document.createElement('table');
  const head = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of ['冲突深度', '左卷样点值', '右卷样点值']) {
    const th = document.createElement('th');
    th.scope = 'col';
    th.textContent = label;
    headRow.append(th);
  }
  head.append(headRow);
  const body = document.createElement('tbody');
  for (const item of conflicts) {
    const tr = document.createElement('tr');
    for (const value of [item.depth, item.left, item.right]) {
      const td = document.createElement('td');
      td.textContent = String(value);
      tr.append(td);
    }
    body.append(tr);
  }
  table.append(head, body);
  wrap.append(table);
  return wrap;
}

async function postJson(route, body) {
  const response = await fetch(API_PREFIX + route, {method: 'POST', body});
  const json = await response.json().catch(() => ({}));
  return {ok: response.ok, json};
}

async function writeScenario(rows) {
  const payload = JSON.stringify({core: 'QV-17', version: 2, encoding: 'plain', rows});
  const response = await request('write', payload);
  return response.arrayBuffer();
}

async function runMerge(left, right) {
  if (running) return;
  running = true;
  const buttons = ['merge-run', 'merge-demo-good', 'merge-demo-conflict', 'merge-demo-unsealed']
    .map(id => by(id));
  buttons.forEach(button => { button.disabled = true; });
  const root = document.createElement('div');
  root.className = 'merge-report';
  root.append(paragraph('正在按物理深度对齐两卷并规划合卷…'));
  showPanel(root);
  try {
    const body = JSON.stringify({left: base64(left), right: base64(right)});
    const planned = await postJson('merge-plan', body);
    if (!planned.ok) {
      const problem = planned.json.error ?? {};
      const code = problem.code ?? 'transport';
      root.replaceChildren(paragraph(`合卷停止交付：${errors[code] ?? code}`, 'bad'));
      const details = problem.details;
      if (details?.side) {
        const issueCode = details.issue?.code;
        root.append(paragraph(`未封卷的一侧是「${details.side === 'left' ? '左卷' : '右卷'}」`
          + `${issueCode ? `（${errors[issueCode] ?? issueCode}）` : ''}，不得生成合卷附件。`, 'bad'));
      }
      return;
    }
    const plan = planned.json;
    if (!plan.mergeable) {
      root.replaceChildren(paragraph(
        `发现 ${plan.conflict_count} 处交叠深度冲突，已交待冲突深度并禁止下载合卷。`, 'bad'));
      root.append(conflictTable(plan.conflicts));
      return;
    }
    root.replaceChildren(paragraph(
      `合卷规划通过：并集 ${plan.points} 个样点、${plan.rows.length} 条连续记录；`
      + `交叠一致去重 ${plan.dedup_points} 点，左侧独有 ${plan.left_points - plan.overlap_points} 点、`
      + `右侧独有 ${plan.right_points - plan.overlap_points} 点，内部空档随记录边界保留。正在生成附件…`, 'ok'));

    const response = await request('merge', body);
    const blob = await response.blob();
    download(blob, '岩页-两班合卷.crvl');
    const audit = await (await request('audit', blob)).json();
    const receipt = audit.receipt;
    root.append(paragraph(receipt.complete
      ? `合卷附件已下载并复核完整：${receipt.verified_rows} 条记录、${receipt.verified_points} 个样点，可再次核验。`
      : '合卷成品复核未通过，请勿交接。', receipt.complete ? 'ok' : 'bad'));
  } catch (error) {
    root.replaceChildren(paragraph(`合卷操作失败：${errors[error.message] ?? error.message ?? 'transport'}`, 'bad'));
  } finally {
    running = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

function bindFileInput(side, inputId, nameId) {
  by(inputId).addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    fileBody(file).then(bytes => {
      if (side === 'left') leftBytes = bytes;
      else rightBytes = bytes;
      by(nameId).textContent = file.name;
    }).catch(error => {
      by(nameId).textContent = '文件读取失败';
      showPanel(paragraph(`无法读取卷文件：${errors[error.message] ?? error.message}`, 'bad'));
    });
  });
}

export function bindMerge() {
  bindFileInput('left', 'merge-left-file', 'merge-left-name');
  bindFileInput('right', 'merge-right-file', 'merge-right-name');

  by('merge-run').addEventListener('click', () => {
    if (!leftBytes || !rightBytes) {
      showPanel(paragraph('请先分别选择左卷与右卷的 .crvl 文件，或使用下方题述场景演练。', 'bad'));
      return;
    }
    void runMerge(leftBytes, rightBytes);
  });

  by('merge-demo-good').addEventListener('click', async () => {
    try {
      if (!demoLeftBytes) demoLeftBytes = await writeScenario(LEFT_SCENARIO);
      const right = await writeScenario(RIGHT_SCENARIO);
      leftBytes = demoLeftBytes;
      rightBytes = right;
      by('merge-left-name').textContent = '题述左卷 · 深度 10[1,2,3] / 15[7,8]';
      by('merge-right-name').textContent = '题述右卷 · 深度 11[2,3,4] / 18[9]';
      await runMerge(leftBytes, rightBytes);
    } catch (error) {
      showPanel(paragraph(`演练制卷失败：${errors[error.message] ?? error.message}`, 'bad'));
    }
  });

  by('merge-demo-conflict').addEventListener('click', async () => {
    try {
      if (!demoLeftBytes) demoLeftBytes = await writeScenario(LEFT_SCENARIO);
      const right = await writeScenario(RIGHT_CONFLICT);
      leftBytes = demoLeftBytes;
      rightBytes = right;
      by('merge-left-name').textContent = '题述左卷 · 深度 10[1,2,3] / 15[7,8]';
      by('merge-right-name').textContent = '冲突右卷 · 深度 11[2,33,4]（第二样点已改）';
      await runMerge(leftBytes, right);
    } catch (error) {
      showPanel(paragraph(`演练制卷失败：${errors[error.message] ?? error.message}`, 'bad'));
    }
  });

  by('merge-demo-unsealed').addEventListener('click', async () => {
    try {
      if (!demoLeftBytes) demoLeftBytes = await writeScenario(LEFT_SCENARIO);
      const response = await request('example?name=short');
      const short = await response.arrayBuffer();
      leftBytes = demoLeftBytes;
      rightBytes = short;
      by('merge-left-name').textContent = '题述左卷 · 深度 10[1,2,3] / 15[7,8]';
      by('merge-right-name').textContent = '未封卷短卷 · 内置 short（末条截断）';
      await runMerge(leftBytes, rightBytes);
    } catch (error) {
      showPanel(paragraph(`演练载入失败：${errors[error.message] ?? error.message}`, 'bad'));
    }
  });
}
