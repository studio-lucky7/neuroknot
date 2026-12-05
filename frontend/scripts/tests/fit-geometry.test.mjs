import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';
// Use the project's compiler so the checks also run on Expo's Node 20 baseline.
const source = await readFile(new URL('../../src/lib/fit-editor.ts', import.meta.url), 'utf8');
const javascript = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { moveFrame, scaleFrame, resizeFrame, parseFrames, framesEqual } = await import('data:text/javascript;base64,' + Buffer.from(javascript).toString('base64'));

const frame = { left: 0.1, top: 0.2, width: 1, height: 1 };
const bounds = { left: 0.2, top: 0.3, width: 0.4, height: 0.2 };
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-10, `${a} != ${b}`);

test('one reference pixel moves the same fraction at any preview size', () => {
  const next = moveFrame(frame, 1 / 1024, -10 / 1024);
  near(next.left - frame.left, 1 / 1024);
  near(next.top - frame.top, -10 / 1024);
  assert.equal(next.width, frame.width);
  assert.equal(frame.left, 0.1);
});
test('size buttons keep the visible artwork centered and preserve its ratio', () => {
  const next = scaleFrame(frame, bounds, 2);
  near(next.left + next.width * (bounds.left + bounds.width / 2), frame.left + frame.width * (bounds.left + bounds.width / 2));
  near(next.top + next.width * (bounds.top + bounds.height / 2), frame.top + frame.width * (bounds.top + bounds.height / 2));
  assert.equal(next.width, next.height);
  assert.equal(next.width, 2);
});
test('corner dragging anchors the visible top-left, including transparent padding', () => {
  const next = resizeFrame(frame, bounds, 0.4, 0.2);
  near(next.width, 2);
  near(next.left + bounds.left * next.width, frame.left + bounds.left * frame.width);
  near(next.top + bounds.top * next.width, frame.top + bounds.top * frame.width);
  assert.equal(next.width, next.height);
  assert.deepEqual(resizeFrame(frame, bounds, 0, 0), frame);
});
test('drag and scale limits cannot produce negative, huge, or distorted frames', () => {
  assert.equal(scaleFrame(frame, bounds, 100).width, 3);
  assert.equal(resizeFrame(frame, bounds, -100, -100).width, 0.1);
  assert.equal(moveFrame(frame, 100, -100).left, 2);
  assert.equal(moveFrame(frame, 100, -100).top, -2);
});
test('import requires the full catalog, finite numbers and uniform scaling', () => {
  assert.deepEqual(parseFrames({ one: frame }, ['one']), { one: frame });
  for (const value of [{}, { one: frame, other: frame }, { one: { ...frame, width: NaN } }, { one: { ...frame, height: 2 } }, { one: { ...frame, path: '/tmp/file' } }]) {
    assert.throws(() => parseFrames(value, ['one']));
  }
  assert.ok(framesEqual({ one: frame }, { one: { ...frame } }));
  assert.ok(!framesEqual({ one: frame }, { one: moveFrame(frame, 0.1, 0) }));
});

test('old hoodie drafts keep every remaining placement while dropping the retired item', () => {
  const legacy = { 'top-1': { ...frame }, 'top-4': { ...frame, left: 0.7 } };
  assert.deepEqual(parseFrames(legacy, ['top-1']), { 'top-1': frame });
  assert.equal(legacy['top-4'].left, 0.7);
  assert.throws(() => parseFrames({ ...legacy, unknown: frame }, ['top-1']));
  assert.throws(() => parseFrames({ 'top-4': frame }, ['top-1']));
});
