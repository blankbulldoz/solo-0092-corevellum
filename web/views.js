import {by} from './api.js';
import {decisions, errors} from './labels.js';

export function message(text) { by('notice').textContent = text; }

function line(items) {
  const tr = document.createElement('tr');
  for (const item of items) {
    const cell = tr.insertCell();
    if (item instanceof Node) cell.append(item);
    else cell.textContent = item;
  }
  return tr;
}

export function inspection(data, source, onSelect) {
  const {receipt, rows, coverage} = data;
  by('inspection').hidden = false;
  by('core').textContent = receipt.core ?? '无法识别岩芯';
  by('origin').textContent = receipt.version ? `${source} · 格式 ${receipt.version}` : source;
  by('verdict').textContent = receipt.complete ? '整卷可交接' : '整卷未通过';
  by('verdict').classList.toggle('complete', receipt.complete);
  by('verified').textContent = `${receipt.verified_rows} / ${receipt.declared_rows ?? '—'}`;
  by('points').textContent = receipt.verified_points.toLocaleString('zh-CN');
  by('volume-size').textContent = receipt.byte_count.toLocaleString('zh-CN');
  by('issue').hidden = !receipt.issue;
  if (receipt.issue) {
    const info = receipt.issue;
    const at = info.row === null ? '' : ` · 记录 ${info.row + 1}`;
    by('issue').textContent = `${errors[info.code] ?? '核验失败'} · 字节 ${info.offset}${at}`;
  }
  by('frames').replaceChildren(...rows.map(row => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = `${row.number + 1}`;
    button.setAttribute('aria-label', `选读记录 ${row.number + 1}`);
    button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => onSelect(row, button));
    return line([button, `[${row.start}, ${row.stop})`, row.encoding === 'plain' ? '原样' : '压缩', row.offset]);
  }));
  by('selected').textContent = rows.length ? '请选择记录。' : '当前卷没有可供选读的记录。';
  by('samples').textContent = '';
  by('preview-form').hidden = !rows.length;
  by('convert').disabled = !receipt.complete;
  by('comparison').hidden = true;
  drawCoverage(coverage);
}

function drawCoverage(coverage) {
  const canvas = by('coverage-strip');
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const end = coverage.observed_through;
  for (const part of coverage.segments) {
    if (part.kind !== 'observed') continue;
    ctx.fillStyle = '#356855';
    ctx.fillRect(part.start * canvas.width / end, 0, (part.stop - part.start) * canvas.width / end, canvas.height);
  }
  by('coverage-caption').textContent = `深度 0–${end}`;
  const gaps = coverage.segments.filter(part => part.kind === 'gap').length;
  by('coverage-text').textContent = `${gaps} 处已知空档${coverage.beyond_unknown ? ' · 核实前缀之后的覆盖未知' : ''}`;
}

const headers = {
  depth: ['深度区间', '结论', '原卷点数', '对照卷点数'],
  row: ['深度', '结论', '原卷点数', '对照卷点数']
};

function segmentLabel(part) {
  return part.start === part.stop - 1 ? String(part.start) : `[${part.start}, ${part.stop})`;
}

function segmentDecision(part) {
  if (part.status !== 'changed') return decisions[part.status];
  const points = part.changed_points === 1 ? '' : ` · ${part.changed_points} 点`;
  return `${decisions.changed} · 深度 ${part.first_change}${part.last_change + 1 > part.first_change + 1 ? `–${part.last_change + 1}` : ''}${points}`;
}

export function comparison(data) {
  by('comparison').hidden = false;
  by('compare-mode').value = data.mode;
  by('comparison-scope').textContent = data.complete_inputs ? '两卷均完成整卷核验。' : '至少一卷仅比较已核实前缀。';
  by('difference-head').replaceChildren(...headers[data.mode].map(title => {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = title;
    return cell;
  }));
  const rows = data.mode === 'depth'
    ? data.segments.map(part => line([
        segmentLabel(part), segmentDecision(part), part.left_points, part.right_points
      ]))
    : data.rows.map(row => line([
        row.depth, decisions[row.status], row.left?.[0] ?? '—', row.right?.[0] ?? '—'
      ]));
  if (!rows.length) rows.push(line(['—', '未发现可比区间', '—', '—']));
  by('differences').replaceChildren(...rows);
}
