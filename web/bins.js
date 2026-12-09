import {by, download, request} from './api.js';
import {binCoverage} from './labels.js';

const PREVIEW_LIMIT = 500;
let renderToken = 0;
let lastReport = null;

function queryString() {
  return new URLSearchParams({
    start: by('bins-start').value,
    end: by('bins-end').value,
    width: by('bins-width').value,
  }).toString();
}

function badge(bin) {
  const span = document.createElement('span');
  span.className = `coverage-badge ${bin.coverage}`;
  span.textContent = binCoverage[bin.coverage] ?? bin.coverage;
  span.title = bin.coverage_kinds.map(kind => binCoverage[kind] ?? kind).join(' + ');
  return span;
}

function cell(text) {
  const td = document.createElement('td');
  td.textContent = text;
  return td;
}

export function renderBins(report) {
  lastReport = report;
  const totals = report;
  const range = report.range;
  by('bins-summary').textContent =
    `${report.core ?? '未知岩芯'} · ${report.complete ? '整卷核验完整' : '仅已核实前缀'} · ` +
    `[${range.start}, ${range.end}) 档宽 ${report.width} · 共 ${report.bin_count} 档` +
    `（末档实际 ${report.bins.at(-1)?.width ?? 0} 点）· 核实样点 ${totals.sample_points}` +
    ` · 已知空档 ${totals.gap_points} · 待核实 ${totals.unknown_points}` +
    ` · 卷身份 ${report.volume_id.slice(0, 12)}`;
  const tbody = by('bins-rows');
  tbody.replaceChildren();
  const visible = report.bins.slice(0, PREVIEW_LIMIT);
  const fragment = document.createDocumentFragment();
  for (const bin of visible) {
    const tr = document.createElement('tr');
    tr.className = `bins-row is-${bin.coverage}`;
    tr.append(
      cell(String(bin.index)),
      cell(`[${bin.start}, ${bin.stop})`),
      cell(String(bin.width)),
      cell(String(bin.sample_points)),
      cell(String(bin.gap_points)),
      cell(String(bin.unknown_points)),
      cell(bin.min === null ? '—' : String(bin.min)),
      cell(bin.max === null ? '—' : String(bin.max)),
    );
    const stateCell = document.createElement('td');
    stateCell.append(badge(bin));
    tr.append(stateCell);
    fragment.append(tr);
  }
  tbody.append(fragment);
  if (report.bin_count > PREVIEW_LIMIT) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 9;
    td.className = 'bins-more';
    td.textContent = `表格仅预览前 ${PREVIEW_LIMIT} 档，完整 ${report.bin_count} 档请导出 JSON 或 CSV。`;
    tr.append(td);
    tbody.append(tr);
  }
}

async function loadReport() {
  const volume = currentVolume;
  if (!volume) return;
  const token = ++renderToken;
  const response = await request(`bins?${queryString()}`, volume.bytes);
  const report = await response.json();
  if (token !== renderToken) return;
  renderBins(report);
}

async function exportReport(format) {
  const volume = currentVolume;
  if (!volume) return;
  const suffix = format === 'csv' ? '&format=csv' : '';
  const response = await request(`bins?${queryString()}${suffix}`, volume.bytes);
  const blob = await response.blob();
  download(blob, format === 'csv' ? '岩页-深度分档.csv' : '岩页-深度分档.json');
}

let currentVolume = () => null;

export function bindBins(getCurrent, safe) {
  currentVolume = getCurrent;
  by('bins-form').addEventListener('submit', event => {
    event.preventDefault();
    safe(loadReport);
  });
  by('bins-json').addEventListener('click', () => safe(() => exportReport('json')));
  by('bins-csv').addEventListener('click', () => safe(() => exportReport('csv')));
}
