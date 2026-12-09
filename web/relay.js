import {by, request} from './api.js';
import {errors} from './labels.js';
import {message} from './views.js';

const SESSION = 'desk-relay-session';
let session = null;
let offset = 0;

function status(text) {
  by('relay-status').textContent = text;
}

function describe(report) {
  const rows = `${report.verified_rows} / ${report.declared_rows ?? '—'}`;
  const stage = report.complete ? '整卷已核实，可交接与转码。' : '仅展示已核实的连续记录，后续仍为未知。';
  return `会话 ${report.session} · 已收 ${report.offset.toLocaleString('zh-CN')} 字节 · 已核实记录 ${rows} · ${stage}`;
}

async function uploadFragment(file) {
  if (!session) {
    session = `${SESSION}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
    offset = 0;
  }
  const buffer = await file.arrayBuffer();
  const route = `relay/upload?session=${encodeURIComponent(session)}&offset=${offset}`;
  const report = await (await request(route, buffer)).json();
  if (report.duplicate) {
    message('该片段已原样接收，复核进度不重复推进。');
  } else {
    offset = report.offset;
    message(report.complete ? '续传卷查验完成。' : '已合并本片段，刷新可信前缀。');
  }
  status(describe(report));
  return report;
}

function bindRelay() {
  by('relay-file').addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    uploadFragment(file).catch(error => {
      message(errors[error.message] ?? '续传失败，已保留当前会话的可读进度。');
    });
  });
  by('relay-close').addEventListener('click', () => {
    if (!session) {
      status('尚未开始续传。');
      return;
    }
    request(`relay/close?session=${encodeURIComponent(session)}`)
      .then(() => {
        status(`会话 ${session} 已结束。`);
        session = null;
        offset = 0;
      })
      .catch(error => message(errors[error.message] ?? '结束会话失败。'));
  });
}

export {bindRelay};
