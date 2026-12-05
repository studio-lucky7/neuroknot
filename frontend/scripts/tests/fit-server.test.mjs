import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve } from 'node:path';
import { createFitServer } from '../fit-server.mjs';

async function fixture(t) {
  const root = await mkdtemp(resolve(tmpdir(), 'neuroknot-fit-'));
  const framesPath = resolve(root, 'frames.json'), catalogPath = resolve(root, 'catalog.json'), backupDir = resolve(root, 'backups');
  const raw = await readFile(new URL('../../src/lib/wardrobe-frames.json', import.meta.url), 'utf8');
  const catalog = await readFile(new URL('../../../backend/auth_service/catalog.json', import.meta.url), 'utf8');
  await writeFile(framesPath, raw); await writeFile(catalogPath, catalog);
  const server = createFitServer({ framesPath, catalogPath, backupDir });
  await new Promise((yes, no) => { server.once('error', no); server.listen(0, '127.0.0.1', yes); });
  t.after(async () => { server.closeAllConnections(); await new Promise(yes => server.close(yes)); await rm(root, { recursive: true }); });
  const base = `http://127.0.0.1:${server.address().port}`;
  const get = () => fetch(base + '/frames', { headers: { Origin: 'http://localhost:8081' } }).then(r => r.json());
  const initial = await get();
  const post = (frames, version = initial.version, extraHeaders = {}) => fetch(base + '/frames', { method: 'POST', headers: { Origin: 'http://localhost:8081', Authorization: `Bearer ${initial.token}`, 'Content-Type': 'application/json', ...extraHeaders }, body: JSON.stringify({ frames, version }) });
  return { framesPath, backupDir, base, get, initial, post, raw };
}

test('saving persists all item frames atomically and backs up the prior file', async t => {
  const f = await fixture(t);
  assert.equal(f.initial.items.length, 22);
  assert.equal(Object.hasOwn(f.initial.frames, 'top-4'), false);
  const next = structuredClone(f.initial.frames); next['wig-1'].left += 1 / 1024;
  const response = await f.post(next);
  assert.equal(response.status, 200);
  const saved = await response.json(), reopened = await f.get();
  assert.deepEqual(reopened.frames, next);
  assert.equal(reopened.version, saved.version);
  assert.notEqual(saved.version, f.initial.version);
  assert.deepEqual(JSON.parse(await readFile(f.framesPath, 'utf8')), next);
  const backups = await readdir(f.backupDir);
  assert.equal(backups.length, 1);
  assert.equal(await readFile(resolve(f.backupDir, backups[0]), 'utf8'), f.raw);
});

test('two windows cannot overwrite each other with a stale version', async t => {
  const f = await fixture(t);
  const a = structuredClone(f.initial.frames), b = structuredClone(f.initial.frames);
  a['wig-1'].left += 0.01; b['wig-1'].left -= 0.01;
  const responses = await Promise.all([f.post(a), f.post(b)]);
  assert.deepEqual(responses.map(r => r.status).sort(), [200, 409]);
  const winner = responses[0].status === 200 ? a : b;
  assert.deepEqual((await f.get()).frames, winner);
  assert.equal((await f.post(b)).status, 409);
});

test('retiring the hoodie preserves old files until an explicit save', async t => {
  const f = await fixture(t);
  const legacy = JSON.parse(f.raw);
  legacy['top-4'] ??= { ...legacy['top-1'] };
  const oldRaw = JSON.stringify(legacy, null, 2) + '\n';
  await writeFile(f.framesPath, oldRaw);
  const snapshot = await f.get();
  assert.equal(Object.hasOwn(snapshot.frames, 'top-4'), false);
  assert.equal(snapshot.items.some(item => item.id === 'top-4'), false);
  assert.deepEqual(snapshot.frames['top-1'], legacy['top-1']);
  assert.equal(await readFile(f.framesPath, 'utf8'), oldRaw);
  assert.equal((await f.post(legacy, snapshot.version)).status, 200);
  const saved = JSON.parse(await readFile(f.framesPath, 'utf8'));
  delete legacy['top-4'];
  assert.deepEqual(saved, legacy);
});

test('invalid or incomplete imports do not change the file', async t => {
  const f = await fixture(t);
  for (const mutate of [
    frames => { delete frames['top-1']; },
    frames => { frames['top-1'].height += 1; },
    frames => { frames['top-1'].left = null; },
    frames => { frames['top-1'].width = frames['top-1'].height = 20; },
    frames => { frames['extra'] = frames['top-1']; },
  ]) {
    const frames = structuredClone(f.initial.frames); mutate(frames);
    assert.equal((await f.post(frames)).status, 422);
    assert.equal(await readFile(f.framesPath, 'utf8'), f.raw);
  }
});

test('only the editor origin with the current local token can write', async t => {
  const f = await fixture(t);
  assert.equal((await f.post(f.initial.frames, f.initial.version, { Origin: 'https://example.com' })).status, 403);
  assert.equal((await f.post(f.initial.frames, f.initial.version, { Authorization: 'Bearer wrong' })).status, 403);
  assert.equal((await f.post(f.initial.frames, f.initial.version, { Origin: '' })).status, 403);
  const preflight = await fetch(f.base + '/frames', { method: 'OPTIONS', headers: { Origin: 'http://localhost:8081' } });
  assert.equal(preflight.status, 200);
  assert.equal(preflight.headers.get('access-control-allow-origin'), 'http://localhost:8081');
  assert.equal(await readFile(f.framesPath, 'utf8'), f.raw);
});
