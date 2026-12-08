import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../../src/lib/study-session.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } });
const { orderedStudyAnswers, recoverStudyCompletion, submissionKey } = await import(`data:text/javascript,${encodeURIComponent(outputText)}`);

test('resuming a fully answered legacy exposure completes it exactly once before summary', async () => {
  const calls = [];
  const complete = async (id) => { calls.push(id); };
  const exposure = { exposure_id: 'legacy', completed: false, quiz: { questions: [{ item_id: 'fact' }] }, answers: [] };
  assert.equal(await recoverStudyCompletion(exposure, complete), exposure);
  const answered = { ...exposure, answers: [{ item_id: 'fact' }] };
  const restored = await recoverStudyCompletion(answered, complete);
  assert.equal(restored.completed, true);
  assert.equal(await recoverStudyCompletion(restored, complete), restored);
  assert.deepEqual(calls, ['legacy']);
});

test('restored answers follow exposure order even when receipts arrive out of order', () => {
  const questions = [{ item_id: 'fact' }, { item_id: 'vocab' }, { item_id: 'inference' }];
  const first = { item_id: 'fact', choice_index: 0, is_correct: true };
  const third = { item_id: 'inference', choice_index: 2, is_correct: false };
  const hidden = { item_id: 'hidden', choice_index: 1, is_correct: true };
  const result = orderedStudyAnswers(questions, [third, first, hidden]);
  assert.deepEqual(result, [first, undefined, third]);
  assert.equal(result.findIndex((answer) => !answer), 1);
});

test('the same exposure and slot retain their key on retry and a new exposure has distinct keys', () => {
  for (const count of [1, 2, 3]) {
    const first = Array.from({ length: count }, (_, i) => submissionKey('exp-1', i));
    const retry = Array.from({ length: count }, (_, i) => submissionKey('exp-1', i));
    const next = Array.from({ length: count }, (_, i) => submissionKey('exp-2', i));
    assert.deepEqual(first, retry);
    assert.equal(new Set([...first, ...next]).size, 2 * count);
  }
});

test('Metro removes the answer-bearing demo fixture from a connected build', () => {
  const prior = process.env.EXPO_PUBLIC_PREDICTION_DEMO;
  delete process.env.EXPO_PUBLIC_PREDICTION_DEMO;
  try {
    const require = createRequire(import.meta.url);
    const config = require('../../metro.config.js');
    const context = {
      originModulePath: fileURLToPath(new URL('../../src/lib/study.ts', import.meta.url)),
    };
    assert.deepEqual(config.resolver.resolveRequest(context, '../data/sample-study.json', 'web'), { type: 'empty' });
  } finally {
    if (prior === undefined) delete process.env.EXPO_PUBLIC_PREDICTION_DEMO;
    else process.env.EXPO_PUBLIC_PREDICTION_DEMO = prior;
  }
});
