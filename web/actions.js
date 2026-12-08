import {base64, by, download, fileBody, request} from './api.js';
import {comparison} from './views.js';

export function bindExchange(current, safe, inspect) {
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
      const quota = by('quota').value.trim();
      const suffix = quota === '' ? '' : `&quota=${encodeURIComponent(quota)}`;
      const response = await request(`convert?version=${version}&encoding=${encoding}${suffix}`, volume.bytes);
      download(await response.blob(), `岩页-格式${version}.crvl`);
    });
  });
  by('forecast').addEventListener('click', () => safe(async () => {
    const volume = current();
    if (!volume) return;
    const [version, encoding] = by('format').value.split(':');
    const quota = by('quota').value.trim();
    const suffix = quota === '' ? '' : `&quota=${encodeURIComponent(quota)}`;
    const plan = await (await request(`convert?version=${version}&encoding=${encoding}&mode=forecast${suffix}`, volume.bytes)).json();
    const note = by('forecast-result');
    note.hidden = false;
    note.textContent = plan.deliverable === false
      ? `预报成品 ${plan.forecast_bytes} 字节，超出配额 ${plan.quota}（差 ${plan.reason.deficit}），无法交付。`
      : `预报成品 ${plan.forecast_bytes} 字节${plan.deliverable ? `，配额 ${plan.quota} 内可交付` : ''}。`;
  }));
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
