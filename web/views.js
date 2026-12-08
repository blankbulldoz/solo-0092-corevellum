import {by} from './api.js';
import {decisions, errors, facts, reconciliations} from './labels.js';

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
  by('reconciliation').hidden = true;
  by('reconcile-download').disabled = true;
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

export function comparison(data) {
  by('comparison').hidden = false;
  by('comparison-scope').textContent = data.complete_inputs ? '两卷均完成整卷核验。' : '至少一卷仅比较已核实前缀。';
  by('differences').replaceChildren(...data.rows.map(row => line([
    row.depth, decisions[row.status], row.left?.[0] ?? '—', row.right?.[0] ?? '—'
  ])));
}

function present(value) {
  return value === null || value === undefined ? '—' : String(value);
}

export function reconciliation(data) {
  by('reconciliation').hidden = false;
  const verdict = by('reconcile-verdict');
  verdict.textContent = `${data.label}${data.delivery_confirmed ? ' · 可作为交付凭据' : ' · 不可作为交付凭据'}`;
  verdict.classList.toggle('confirmed', data.delivery_confirmed);
  verdict.classList.toggle('rejected', !data.delivery_confirmed);
  by('reconcile-caption').textContent = data.delivery_confirmed
    ? `本卷字节 ${data.volume.volume_id}` : `本卷字节 ${data.volume.volume_id} · 结论不确认交付，保留身份事实以供复核。`;
  by('reconcile-note').textContent = '';
  by('reconcile-facts').replaceChildren(...data.facts.map(item => line([
    facts[item.name] ?? item.name, item.receipt === null ? '缺' : present(item.receipt),
    present(item.volume), item.match === null ? '无法比对' : item.match ? '相符' : '不符'
  ])));
  const notes = [];
  if (data.missing?.length) notes.push(`缺少字段：${data.missing.join('、')}`);
  if (data.invalid?.length) notes.push(`字段不可用：${data.invalid.join('、')}`);
  if (data.volume.issue) notes.push(`收件卷首处故障：${errors[data.volume.issue.code] ?? data.volume.issue.code} · 字节 ${data.volume.issue.offset}`);
  if (data.receipt.issue) notes.push(`寄件凭单记录故障：${data.receipt.issue.code ?? '未知'}`);
  by('reconcile-note').textContent = notes.join('；');
  by('reconcile-note').hidden = !notes.length;
  by('reconcile-download').disabled = false;
}

