// Local development only. This process can write one fixed artwork-layout file.
import http from 'node:http';
import { readFile, writeFile, rename, mkdir, unlink } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const defaultOrigins = ['http://localhost:8081', 'http://127.0.0.1:8081'];
const digest = text => createHash('sha256').update(text).digest('hex');
const fail = (status, message) => Object.assign(new Error(message), { status });

export function validateFrames(value, ids) {
  if (!value || typeof value !== 'object' || Array.isArray(value) ||
    Object.keys(value).filter(id => id !== 'top-4' || ids.includes(id)).length !== ids.length || ids.some(id => !Object.hasOwn(value, id))) throw fail(422, '모든 아이템의 배치가 필요합니다.');
  const result = {};
  for (const id of ids) {
    const f = value[id];
    if (!f || typeof f !== 'object' || Object.keys(f).sort().join() !== 'height,left,top,width' ||
      ![f.left, f.top, f.width, f.height].every(v => typeof v === 'number' && Number.isFinite(v)) ||
      Math.abs(f.left) > 2 || Math.abs(f.top) > 2 || f.width < 0.1 || f.width > 3 || f.width !== f.height) throw fail(422, `${id}: 위치·크기·비율을 확인해 주세요.`);
    result[id] = { left: f.left, top: f.top, width: f.width, height: f.height };
  }
  return result;
}

export function createFitServer({ framesPath = resolve(frontend, 'src/lib/wardrobe-frames.json'), catalogPath = resolve(frontend, '../backend/auth_service/catalog.json'), backupDir = resolve(frontend, '../.local/fit-editor/backups'), origins = defaultOrigins } = {}) {
  const token = randomBytes(32).toString('hex');
  // Serialize check-and-write so two editor windows cannot overwrite each other.
  let writeQueue = Promise.resolve();
  const withWriteLock = task => {
    const pending = writeQueue.then(task);
    writeQueue = pending.catch(() => {});
    return pending;
  };
  return http.createServer(async (req, res) => {
    const reply = (status, value) => {
      if (!res.destroyed) { res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' }); res.end(JSON.stringify(value)); }
    };
    try {
      // Reject DNS rebinding and cross-site requests, including simple POSTs.
      if (!/^(localhost|127\.0\.0\.1)(:\d+)?$/.test(req.headers.host ?? '')) throw fail(403, '이 컴퓨터에서만 사용할 수 있어요.');
      const origin = req.headers.origin;
      if (origin && !origins.includes(origin)) throw fail(403, '허용되지 않은 편집 화면입니다.');
      if (origin) { res.setHeader('Access-Control-Allow-Origin', origin); res.setHeader('Vary', 'Origin'); }
      if (req.url === '/health' && req.method === 'GET') return reply(200, { service: 'neuroknot-fit-editor', version: 1 });
      if (req.url !== '/frames') throw fail(404, '없는 경로입니다.');
      if (req.method === 'OPTIONS') {
        if (!origin) throw fail(403, '편집 화면을 다시 열어 주세요.');
        res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
        res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization');
        return reply(200, { ok: true });
      }
      const items = JSON.parse(await readFile(catalogPath, 'utf8'));
      const ids = items.map(item => item.id);
      if (req.method === 'GET') {
        const raw = await readFile(framesPath, 'utf8');
        return reply(200, { frames: validateFrames(JSON.parse(raw), ids), items, version: digest(raw), token });
      }
      if (req.method !== 'POST') throw fail(405, '지원하지 않는 요청입니다.');
      const received = Buffer.from(req.headers.authorization ?? '');
      const expected = Buffer.from(`Bearer ${token}`);
      if (!origin || received.length !== expected.length || !timingSafeEqual(received, expected)) throw fail(403, '다시 연결한 뒤 저장해 주세요.');
      if (!(req.headers['content-type'] ?? '').startsWith('application/json')) throw fail(415, 'JSON 배치 파일이 필요합니다.');
      if (Number(req.headers['content-length']) > 65536) throw fail(413, '배치 파일이 너무 큽니다.');
      let body = '', length = 0;
      for await (const chunk of req) { length += chunk.length; if (length > 65536) throw fail(413, '배치 파일이 너무 큽니다.'); body += chunk; }
      let data;
      try { data = JSON.parse(body); } catch { throw fail(400, '배치 파일 형식을 확인해 주세요.'); }
      if (!data || typeof data !== 'object' || Array.isArray(data)) throw fail(422, '배치 파일 형식을 확인해 주세요.');
      const frames = validateFrames(data.frames, ids);
      const saved = await withWriteLock(async () => {
        const current = await readFile(framesPath, 'utf8');
        if (data.version !== digest(current)) throw fail(409, '다른 곳에서 배치가 변경됐어요. 현재 배치를 다시 불러와 주세요.');
        const next = JSON.stringify(frames, null, 2) + '\n';
        if (next !== current) {
          await mkdir(backupDir, { recursive: true });
          await writeFile(resolve(backupDir, `${Date.now()}-${randomBytes(4).toString('hex')}.json`), current, { flag: 'wx' });
          const temporary = `${framesPath}.${randomBytes(6).toString('hex')}.tmp`;
          try { await writeFile(temporary, next, { flag: 'wx' }); await rename(temporary, framesPath); }
          finally { await unlink(temporary).catch(() => {}); }
        }
        return { frames, version: digest(next) };
      });
      reply(200, saved);
    } catch (error) { reply(error.status ?? 500, { message: error.status ? error.message : '저장 파일을 확인하지 못했어요. 실행 창을 확인해 주세요.' }); }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const server = createFitServer();
  server.listen(8788, '127.0.0.1', () => console.log('피팅 저장 연결: http://127.0.0.1:8788'));
  server.on('error', error => { console.error(error.message); process.exitCode = 1; });
}
