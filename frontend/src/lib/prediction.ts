import { ApiError, request } from './auth';
import type { Skill } from './study';

export const PREDICTION_DEMO = process.env.EXPO_PUBLIC_PREDICTION_DEMO === '1';
export type QuestionCount = 1 | 2 | 3;
export type QuizQuestion = { item_id: string; stem: string; options: string[] };
export type StudyAnswer = { item_id: string; choice_index: number; is_correct: boolean };
export type Explanation = {
  item_id: string;
  skill?: Skill;
  answer_index: number;
  explanation: string;
  evidence: string;
  distractors: { option_index: number; why_wrong: string }[];
};
export type Exposure = {
  exposure_id: string;
  sequence: string;
  quiz: {
    passage_id: string;
    quiz_version: string;
    passage_body: string;
    title?: string;
    category?: string;
    source?: string;
    source_url?: string;
    license?: string;
    difficulty?: number | null;
    questions: QuizQuestion[];
  };
  answers: StudyAnswer[];
  completed: boolean;
  abandoned?: boolean;
};
export type Analytics = {
  as_of: string;
  daily_goal: number | null;
  summary: {
    first_attempts: number;
    correct_first_attempts: number;
    observed_accuracy: number | null;
    completed_sessions: number;
    abandoned_sessions: number;
  };
  weekly: {
    streak_days: number;
    days: { date: string; first_attempts: number; completed_sessions: number }[];
  };
  skills: Record<Skill, { attempts: number; status: 'observed' | 'insufficient_data' | 'no_data'; trend: 'up' | 'steady' | 'down' | null }>;
};
export type UnavailableReason = 'catalog_empty' | 'already_seen';
type Plan = { quiz: { plan_token: string } | null; unavailable_reason?: UnavailableReason | null };
export type PredictionSettings = { questions_per_passage: QuestionCount; revision?: string };

export function prediction(token: string) {
  const exposure = (id: string) => `/prediction/exposures/${encodeURIComponent(id)}`;
  return {
    current: () => request<Exposure | null>('/prediction/exposures/current', undefined, token),
    getExposure: (id: string) => request<Exposure>(exposure(id), undefined, token),
    recommend: () => request<Plan>('/prediction/next', undefined, token),
    confirm: (plan_token: string) => request<Exposure>('/prediction/exposures', { plan_token }, token),
    submit: (exposure_id: string, item_id: string, submission_id: string, choice_index: number) =>
      request<{ is_correct: boolean }>('/prediction/submissions', { exposure_id, item_id, submission_id, choice_index }, token),
    abandon: (id: string) => request(`${exposure(id)}/abandon`, {}, token),
    complete: (id: string) => request(`${exposure(id)}/complete`, {}, token),
    explanations: (id: string) =>
      request<{ items: Explanation[] }>(`${exposure(id)}/explanations`, undefined, token),
    analytics: () => request<Analytics>('/prediction/analytics?timezone=Asia%2FSeoul', undefined, token),
    settings: () => request<PredictionSettings>('/prediction/settings', undefined, token),
    setQuestionCount: (questions_per_passage: QuestionCount, expected_revision?: string) =>
      request<PredictionSettings>('/prediction/settings', { questions_per_passage, expected_revision }, token, 'PATCH'),
  };
}

export function predictionError(error: unknown) {
  if (error instanceof ApiError) {
    if (error.code === 'plan_expired' || error.code === 'plan_changed' || error.code === 'invalid_plan') return '추천이 바뀌었어요. 다시 시도해 주세요.';
    if (error.code === 'settings_changed') return '다른 곳에서 학습 설정을 바꿨어요. 설정을 다시 불러와 주세요.';
    if (error.status === 409) return '학습 기록이 바뀌었어요. 다시 불러와 주세요.';
    if (error.status === 422) return '답안을 확인한 뒤 다시 시도해 주세요.';
  }
  return '학습 서버에 연결하지 못했어요. 연결을 확인하고 다시 시도해 주세요.';
}
