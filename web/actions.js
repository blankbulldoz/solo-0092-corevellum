import {base64, by, download, fileBody, request} from './api.js';
import {comparison, reconciliation} from './views.js';

async function readReceipt(file) {
  const text = await file.text();
  try {
    const value = JSON.parse(text);
    if (value && typeof value === 'object' && !Array.isArray(value)) return JSON.stringify(value);
  } catch (error) {
    // Fall through and embed the raw document; the service decides validity.
  }
  return JSON.stringify(text);
}

export function bindExchange(current, safe, inspect) {
  let lastConclusion = null;
  by('receipt').addEventListener('click', () => safe(async () => {
    const volume = current();
    if (!volume) return;
    const response = await request('receipt', volume.bytes);
    download(await response.blob(), '岩页-复核凭单.json');
  }));
  by('convert-form').addEventListener('submit', event => {
    event.preventDefault();
    safe(async () => {
      const volume = current();
      if (!volume) return;
      const [version, encoding] = by('format').value.split(':');
      const response = await request(`convert?version=${version}&encoding=${encoding}`, volume.bytes);
      download(await response.blob(), `岩页-格式${version}.crvl`);
    });
  });
  by('second-file').addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    safe(async () => {
      const volume = current();
      if (!volume) return;
      const body = JSON.stringify({left: base64(volume.bytes), right: base64(await fileBody(file))});
      const result = await (await request('compare', body)).json();
      if (current() === volume) comparison(result);
    });
  });
  by('receipt-file').addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    safe(async () => {
      const volume = current();
      if (!volume) return;
      const body = JSON.stringify({volume: base64(volume.bytes), receipt: await readReceipt(file)});
      const result = await (await request('reconcile', body)).json();
      if (current() !== volume) return;
      lastConclusion = result;
      reconciliation(result);
    });
  });
  by('reconcile-download').addEventListener('click', () => {
    if (!lastConclusion) return;
    const text = JSON.stringify(lastConclusion, null, 2);
    download(new Blob([text], {type: 'application/json'}), '岩页-核对结论.json');
  });
  by('writer-form').addEventListener('submit', event => {
    event.preventDefault();
    safe(async () => {
      const response = await request('write', by('scan').value);
      const blob = await response.blob();
      download(blob, '岩页-扫描卷.crvl');
      await inspect(blob.arrayBuffer(), '本次制卷');
    });
  });
}
