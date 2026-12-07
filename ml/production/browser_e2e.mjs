// Run against a disposable, seeded service and a production-mode Expo web export.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

const require = createRequire(import.meta.url);
const { chromium } = require(resolve(process.env.PREDICTION_PLAYWRIGHT));
const web = process.env.PREDICTION_WEB_URL ?? 'http://127.0.0.1:8082';
const browser = await chromium.launch({
  executablePath: process.env.PREDICTION_CHROME || undefined,
  headless: true,
});
const page = await browser.newPage();
page.setDefaultTimeout(20000);
const button = (name) => page.getByRole('button', { name, exact: true });
const text = (name) => page.getByText(name, { exact: true });
const responseFor = (path, method) => page.waitForResponse(
  (response) => new URL(response.url()).pathname === path && response.request().method() === method,
);
const tab = (name) => page.getByRole('tab', { name, exact: true });
const openReading = () => page.getByRole('button', { name: /학습 시작하기|추가 학습하기/ }).click();

try {
  await page.goto(web);
  await button('회원가입').click();
  const email = `browser-${randomUUID()}@example.com`;
  await page.getByLabel('이메일', { exact: true }).fill(email);
  const password = randomUUID();
  await page.getByLabel('비밀번호', { exact: true }).fill(password);
  await page.getByLabel('비밀번호 확인', { exact: true }).fill(password);
  await button('회원가입').click();
  await button('나의 읽기 설정하기').click();
  for (const choice of ['컴퓨터/IT', '전체 흐름은 따라가요', '매일 읽는 습관', '3문제']) {
    await text(choice).click();
    await button('다음').click();
  }
  await text('핵심부터 간단히').click();
  await button('나의 읽기 시작하기').click();
  await page.waitForURL('**/study');
  console.log('Browser login and onboarding verified');

  const sessions = [];
  for (const count of [1, 2, 3]) {
    if (count !== 1) await button('이전 화면으로 돌아가기').click();
    await tab('프로필').click();
    await button('설정').click();
    const [settingsReply] = await Promise.all([
      responseFor('/prediction/settings', 'PATCH'), text(`${count}문항`).click(),
    ]);
    assert.equal(settingsReply.status(), 200);
    assert.equal((await settingsReply.json()).questions_per_passage, count);

    await button('이전 화면으로 돌아가기').click();
    await tab('학습').click();
    const [confirmedReply] = await Promise.all([responseFor('/prediction/exposures', 'POST'), (async () => {
      await openReading();
      if (count !== 1) await button('다음 지문 읽기').click();
    })()]);
    assert.equal(confirmedReply.status(), 200);
    const exposure = await confirmedReply.json();
    assert.equal(exposure.quiz.questions.length, count);
    assert.equal(exposure.quiz.questions.some((q) => 'answer_index' in q || 'explanation' in q), false);
    await button('읽기 완료').click();
    for (let index = 0; index < count; index++) {
      await page.getByRole('radio').first().click();
      const submitted = responseFor('/prediction/submissions', 'POST');
      await button('정답 확인').click();
      const submission = await submitted;
      assert.equal(submission.status(), 200);
      assert.equal(submission.request().postDataJSON().item_id, exposure.quiz.questions[index].item_id);
      if (count === 2 && index === 0) {
        await page.reload();
        await page.getByLabel('이메일', { exact: true }).fill(email);
        await page.getByLabel('비밀번호', { exact: true }).fill(password);
        await button('로그인').click();
        await page.waitForURL('**/study');
        const [current] = await Promise.all([
          responseFor('/prediction/exposures/current', 'GET'), openReading(),
        ]);
        const recovered = await current.json();
        assert.equal(recovered.exposure_id, exposure.exposure_id);
        assert.equal(recovered.answers.length, 1);
      } else if (index + 1 !== count) {
        await button('다음 문제').click();
      }
    }
    const explained = responseFor(`/prediction/exposures/${exposure.exposure_id}/explanations`, 'GET');
    await button('해설 보기').click();
    const explanation = await explained;
    assert.equal(explanation.status(), 200);
    assert.equal((await explanation.json()).items.length, count);
    await button('결과로 돌아가기').click();
    await text('오늘의 학습 결과').waitFor();
    sessions.push({ count, passage_id: exposure.quiz.passage_id });
    console.log(`Browser completed ${count}-item exposure`);
  }

  const analytics = responseFor('/prediction/analytics', 'GET');
  await button('학습 완료').click();
  const report = (await analytics);
  assert.equal(report.status(), 200);
  const summary = (await report.json()).summary;
  assert.equal(summary.first_attempts, 6);
  assert.equal(summary.completed_sessions, 3);
  let abandoned = 0;
  if (process.env.PREDICTION_CHECK_EXHAUSTION === '1') {
    const endpoint = '**/prediction/exposures';
    let confirmationIntercepted = false;
    const lostConfirmation = async (route) => {
      if (confirmationIntercepted || route.request().method() !== 'POST') return route.continue();
      confirmationIntercepted = true;
      const committed = await route.fetch();
      assert.equal(committed.status(), 200);
      await route.fulfill({ response: committed, status: 503,
        json: { detail: { code: 'retry_request', message: 'test' } } });
    };
    await page.route(endpoint, lostConfirmation);
    await openReading();
    await button('다시 시도').click();
    const abandonedIds = new Set();
    for (let index = 0; index < 7; index++) {
      await button('지문 건너뛰기').click();
      const abandonedReply = page.waitForResponse((response) =>
        new URL(response.url()).pathname.endsWith('/abandon') && response.request().method() === 'POST',
      );
      await button('이 지문 건너뛰기 확인').click();
      const reply = await abandonedReply;
      assert.equal(reply.status(), 200);
      const result = await reply.json();
      assert.equal(result.status, 'abandoned');
      assert.equal(abandonedIds.has(result.exposure_id), false);
      abandonedIds.add(result.exposure_id);
      abandoned++;
    }
    await text('현재 제공된 지문을 모두 읽었거나 건너뛰었어요.').waitFor();
    assert.equal(confirmationIntercepted, true);
    console.log('Browser verified lost confirmation recovery, explicit abandonment and real catalog exhaustion');
  }
  console.log(JSON.stringify({ sessions, first_attempts: summary.first_attempts, completed_sessions: 3,
    reloaded_after_first_answer: true, abandoned_sessions: abandoned }, null, 2));
} finally {
  await browser.close();
}
