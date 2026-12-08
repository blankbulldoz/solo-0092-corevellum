export const by = id => document.getElementById(id);
const prefix = '/corevellum/api/';
export const maxVolumeBytes = 4 * 1024 * 1024;

export async function request(route, body) {
  const response = await fetch(prefix + route, body === undefined ? {} : {method: 'POST', body});
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(problem.error?.code ?? 'transport');
  }
  return response;
}

export function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function fileBody(file) {
  if (file.size > maxVolumeBytes) throw new Error('packet_budget');
  return file.arrayBuffer();
}

export function base64(buffer) {
  const bytes = new Uint8Array(buffer);
  const parts = [];
  for (let at = 0; at < bytes.length; at += 8192) {
    parts.push(String.fromCharCode(...bytes.subarray(at, at + 8192)));
  }
  return btoa(parts.join(''));
}
