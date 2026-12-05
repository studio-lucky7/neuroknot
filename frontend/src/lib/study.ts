// 오늘 학습할 지문과 문항을 가져오는 곳.
// 지금은 앱에 넣어 둔 실제 생성 결과(sample-study.json)를 쓰고,
// 서버 API가 생기면 getTodayStudy 안쪽만 바꾸면 화면 코드는 그대로 쓸 수 있다.

import sample from '@/data/sample-study.json';

export type Skill = 'fact' | 'inference' | 'vocab' | 'main_idea';

export const SKILL_LABELS: Record<Skill, string> = {
  fact: '사실 확인',
  inference: '추론',
  vocab: '어휘',
  main_idea: '중심 내용',
};

export type Passage = {
  id: string;
  title: string;
  category: string;
  source: string;
  source_url: string;
  license: string;
  body: string;
};

export type Question = {
  skill: Skill;
  stem: string;
  options: string[];
  // 임시: 지금은 앱에서 채점한다. 서버 채점이 붙으면 앱으로 내려보내지 않는다.
  answer_index: number;
  evidence: string;
  explanation: string;
  distractors: { option_index: number; why_wrong: string }[];
};

export type Study = {
  passage: Passage;
  quiz_id: string | null;
  difficulty: number;
  questions: Question[];
};

const STUDIES = sample.items as Study[];

// 날짜마다 다른 지문이 나오도록 하는 숫자 (같은 날에는 늘 같은 지문)
function dayNumber(date: Date) {
  return Math.floor(
    Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000
  );
}

/**
 * 오늘의 학습 한 편.
 * 임시 규칙: 고른 관심 분야의 지문 중에서 날짜에 따라 돌아가며 고른다.
 * 실제로는 슬라이스 1(추천)이 지문을, 슬라이스 3(성장)이 문항을 정한다.
 */
export function getTodayStudy(categories: string[], date = new Date()): Study {
  const matched = STUDIES.filter((s) => categories.includes(s.passage.category));
  const pool = matched.length > 0 ? matched : STUDIES;
  return pool[dayNumber(date) % pool.length];
}

/** 선택지 번호로 그 오답의 설명을 찾는다. 정답이면 null. */
export function whyWrong(question: Question, optionIndex: number) {
  return question.distractors.find((d) => d.option_index === optionIndex)?.why_wrong ?? null;
}
