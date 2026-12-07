import type { Exposure, QuizQuestion, StudyAnswer } from './prediction';

export function orderedStudyAnswers(questions: readonly QuizQuestion[], answers: readonly StudyAnswer[]) {
  const byId = new Map(answers.map((answer) => [answer.item_id, answer]));
  return questions.map((question) => byId.get(question.item_id));
}

export function submissionKey(exposureId: string, slot: number) {
  return `answer-${exposureId}-${slot}`;
}

export async function recoverStudyCompletion(exposure: Exposure, complete: (id: string) => Promise<unknown>) {
  if (exposure.completed || !exposure.quiz.questions.length ||
      !orderedStudyAnswers(exposure.quiz.questions, exposure.answers).every(Boolean)) return exposure;
  await complete(exposure.exposure_id);
  return { ...exposure, completed: true };
}
