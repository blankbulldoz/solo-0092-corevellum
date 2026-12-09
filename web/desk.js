import {by, fileBody, request} from './api.js';
import {bindExchange} from './actions.js';
import {bindBins} from './bins.js';
import {errors} from './labels.js';
import {inspection, message} from './views.js';

let current = null;
let loadNumber = 0;
let previewNumber = 0;

async function safe(action) {
  try { await action(); }
  catch (error) { message(errors[error.message] ?? '无法完成本次操作。'); }
}

async function inspect(pendingBytes, name) {
  const token = ++loadNumber;
  try {
    const bytes = await pendingBytes;
    const report = await (await request('audit', bytes)).json();
    if (token !== loadNumber) return;
    current = {bytes, row: null};
    inspection(report, name, select);
    message(report.receipt.complete ? '卷查验完成。' : '已显示本次可以核实的记录。');
    by('frames').querySelector('button')?.click();
  } catch (error) {
    if (token === loadNumber) throw error;
  }
}

function select(row, button) {
  current.row = row;
  by('frames').querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
  button.setAttribute('aria-pressed', 'true');
  by('start').value = 0;
  by('start').max = row.points - 1;
  by('count').value = Math.min(row.points, 16);
  by('count').max = Math.min(row.points, 128);
  by('selected').textContent = `记录 ${row.number + 1} · ${row.points} 点 · 字节 [${row.offset}, ${row.end})`;
  by('samples').textContent = '';
  safe(showSamples);
}

async function showSamples() {
  const volume = current;
  const row = volume?.row;
  if (!row) return;
  const token = ++previewNumber;
  const query = new URLSearchParams({row: row.number, start: by('start').value, count: by('count').value});
  const result = await (await request(`preview?${query}`, volume.bytes)).json();
  if (current === volume && token === previewNumber) by('samples').textContent = result.samples.join(' · ');
}

function loadExample(name) {
  return inspect(request(`example?name=${encodeURIComponent(name)}`).then(response => response.arrayBuffer()),
    by('example').selectedOptions[0].textContent);
}

by('load-form').addEventListener('submit', event => { event.preventDefault(); safe(() => loadExample(by('example').value)); });
by('volume-file').addEventListener('change', event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (file) safe(() => inspect(fileBody(file), file.name));
});
by('preview-form').addEventListener('submit', event => { event.preventDefault(); safe(showSamples); });
bindExchange(() => current, safe, inspect);
bindBins(() => current, safe);

safe(async () => {
  const items = await (await request('examples')).json();
  for (const [id, label] of Object.entries(items)) by('example').add(new Option(label, id));
  by('example').value = 'sealed';
  if (!loadNumber) await loadExample('sealed');
});
