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
      const body = JSON.stringify({left: base64(volume.bytes), right: base64(await fileBody(file)),
                                   mode: by('compare-mode').value});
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
