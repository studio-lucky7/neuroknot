import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createFitServer } from './fit-server.mjs';

const require = createRequire(import.meta.url);
const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const children = [];
let server;
let stopping = false;
function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  for (const child of children) child.kill('SIGINT');
  server?.close();
  process.exitCode = code;
}
process.on('SIGINT', () => stop());
process.on('SIGTERM', () => stop());
async function probe(url) {
  try { return await fetch(url, { signal: AbortSignal.timeout(1200) }); } catch { return null; }
}
try {
  const bridge = await probe('http://127.0.0.1:8788/health');
  if (bridge) {
    if ((await bridge.json()).service !== 'neuroknot-fit-editor') throw Error('8788번 포트를 다른 프로그램이 사용하고 있어요.');
  } else {
    server = createFitServer();
    await new Promise((yes, no) => { server.once('error', no); server.listen(8788, '127.0.0.1', yes); });
  }
  const metro = await probe('http://127.0.0.1:8081/status');
  if (metro) {
    if (!(await metro.text()).includes('packager-status:running')) throw Error('8081번 포트를 다른 프로그램이 사용하고 있어요.');
  } else {
    const cli = resolve(dirname(require.resolve('expo/package.json')), 'bin/cli');
    const child = spawn(process.execPath, [cli, 'start', '--localhost', '--port', '8081', '--max-workers', '2'], { cwd: frontend, stdio: 'inherit', env: process.env });
    children.push(child);
    child.on('error', error => { console.error(error.message); stop(1); });
    child.on('exit', code => stop(code ?? 0));
  }
  console.log('\n피팅 편집 화면: http://localhost:8081/fit-editor\n이 실행 창을 열어 두세요. 저장하면 앱 배치에 반영됩니다.\n종료: Ctrl+C\n');
} catch (error) { console.error(error.message); stop(1); }
