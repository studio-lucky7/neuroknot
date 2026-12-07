import { Image } from 'expo-image';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useRouter } from 'expo-router';
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronUp,
  ExternalLink,
  Lightbulb,
  Quote,
  Star,
  X,
} from 'lucide-react-native';
import { useEffect, useRef, useState, type ComponentRef } from 'react';
import { Linking, Modal, Pressable, ScrollView, Text, View } from 'react-native';
import Animated, { FadeIn, FadeInRight } from 'react-native-reanimated';
import { SafeAreaView } from 'react-native-safe-area-context';

import { BackButton } from '@/components/BackButton';
import { DecorCircle } from '@/components/DecorCircle';
import { NutBubble } from '@/components/NutBubble';
import { PrimaryButton } from '@/components/PrimaryButton';
import { brand } from '@/constants/brand';
import { categoryLabel } from '@/constants/categories';
import { useAppState } from '@/lib/app-state';
import { ApiError, useAuth } from '@/lib/auth';
import {
  PREDICTION_DEMO,
  prediction,
  predictionError,
  type Explanation,
  type Exposure,
  type QuizQuestion,
  type StudyAnswer,
  type UnavailableReason,
} from '@/lib/prediction';
import { orderedStudyAnswers, recoverStudyCompletion, submissionKey } from '@/lib/study-session';
import {
  getTodayStudy,
  SKILL_LABELS,
  whyWrong,
  type Passage,
  type Study,
} from '@/lib/study';

const KOGL_TYPE1_URL = 'https://www.kogl.or.kr/info/licenseType1.do';
const HIGHLIGHT_BG = 'rgba(255, 184, 0, 0.28)';
// 근거 위치 보기에서 지문 블록이 스크롤 영역 맨 위로부터 떨어진 거리 (위 여백 8 + 카드 안쪽 24 + 돌아가기 버튼 36 + 간격 20)
const PEEK_TOP_OFFSET = 88;

// reading: 지문 읽기 → quiz: 문제 풀기 → explanation: 해설 → (다음 문제) → summary: 결과
type Mode = 'reading' | 'quiz' | 'explanation' | 'summary';

export default function ReadingScreen() {
  return PREDICTION_DEMO ? <DemoReading /> : <ConnectedReading />;
}

const LAST_EXPOSURE = 'prediction:last-exposure';

function ConnectedReading() {
  const { token, expireSession } = useAuth();
  const [load, setLoad] = useState({ revision: 0, next: false });
  const [state, setState] = useState<{ status: 'loading' | 'ready' | 'empty' | 'error'; exposure?: Exposure; error?: string; unavailable?: UnavailableReason | null }>({ status: 'loading' });
  const plan = useRef<string | null>(null);

  const reload = (next: boolean) => {
    setState({ status: 'loading' });
    setLoad((previous) => ({ revision: previous.revision + 1, next }));
  };

  const nextPassage = () => {
    plan.current = null;
    reload(true);
  };

  useEffect(() => {
    if (!token) return;
    let active = true;
    const client = prediction(token);
    let unavailable: UnavailableReason | null = null;
    async function open() {
      const current = await client.current();
      if (current !== null) {
        if (active) plan.current = null;
        return current;
      }
      if (!load.next) {
        // The server authorizes every lookup, including a saved ID from another login.
        const saved = await AsyncStorage.getItem(LAST_EXPOSURE).catch(() => null);
        if (saved) {
          try {
            const previous = await client.getExposure(saved);
            if (!previous.abandoned) {
              if (active) plan.current = null;
              return previous;
            }
          } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 404) throw error;
          }
        }
      }
      if (!plan.current) {
        const recommendation = await client.recommend();
        unavailable = recommendation.unavailable_reason ?? null;
        if (!active || !recommendation.quiz) return null;
        plan.current = recommendation.quiz.plan_token;
      }
      const exposure = await client.confirm(plan.current);
      if (active) plan.current = null;
      return exposure;
    }
    void open().then(async (opened) => {
      if (!active) return;
      const exposure = opened ? await recoverStudyCompletion(opened, client.complete) : null;
      if (!active) return;
      if (exposure) await AsyncStorage.setItem(LAST_EXPOSURE, exposure.exposure_id).catch(() => {});
      if (active) setState(exposure ? { status: 'ready', exposure } : { status: 'empty', unavailable });
    }).catch((error) => {
      if (!active) return;
      if (error instanceof ApiError) {
        if (error.status === 401) { expireSession(token); return; }
        if (error.code === 'plan_expired' || error.code === 'plan_changed' || error.code === 'invalid_plan') {
          plan.current = null;
        }
      }
      setState({ status: 'error', error: predictionError(error) });
    });
    return () => { active = false; };
  }, [expireSession, load, token]);

  const exposure = state.exposure;
  if (!token || !exposure || state.status !== 'ready') {
    const emptyMessage = state.unavailable === 'already_seen'
      ? '현재 제공된 지문을 모두 읽었거나 건너뛰었어요.'
      : state.unavailable === 'catalog_empty'
        ? '아직 풀 수 있는 문항이 발행되지 않았어요.'
        : '현재 풀 수 있는 새 지문이 없어요.';
    return (
      <SafeAreaView style={{ flex: 1, backgroundColor: brand.cream }} className="px-5 pt-3">
        <BackButton />
        <View className="flex-1 items-center justify-center gap-5">
          <Text accessibilityRole={state.status === 'error' ? 'alert' : 'text'} className="text-center text-base font-bold text-brand-ink">
            {state.status === 'error' ? state.error : state.status === 'empty' ? emptyMessage : '학습 기록을 불러오는 중이에요…'}
          </Text>
          {(state.status === 'error' || state.status === 'empty') && (
            <PrimaryButton label="다시 시도" onPress={() => reload(load.next)} />
          )}
        </View>
      </SafeAreaView>
    );
  }

  const client = prediction(token);
  const call = async <T,>(action: () => Promise<T>) => {
    try { return await action(); } catch (error) {
      if (error instanceof ApiError && error.status === 401) expireSession(token);
      throw error;
    }
  };
  const quiz = exposure.quiz;
  return (
    <ReadingFlow
      key={`${exposure.exposure_id}:${load.revision}`}
      passage={{
        id: quiz.passage_id, body: quiz.passage_body, title: quiz.title ?? '읽기 지문',
        category: quiz.category ?? '', source: quiz.source ?? '', source_url: quiz.source_url ?? '',
        license: quiz.license ?? '',
      }}
      difficulty={quiz.difficulty ?? undefined}
      questions={quiz.questions}
      initialAnswers={exposure.answers}
      initiallyCompleted={exposure.completed}
      submit={(question, slot, index) => call(() => client.submit(exposure.exposure_id, question.item_id, submissionKey(exposure.exposure_id, slot), index))}
      getExplanations={async () => (await call(() => client.explanations(exposure.exposure_id))).items}
      abandon={async () => {
        await call(() => client.abandon(exposure.exposure_id));
        await AsyncStorage.removeItem(LAST_EXPOSURE).catch(() => {});
        nextPassage();
      }}
      refresh={() => reload(false)}
      dismiss={() => { void AsyncStorage.removeItem(LAST_EXPOSURE).catch(() => {}); }}
      next={nextPassage}
    />
  );
}

function DemoReading() {
  const { profile } = useAppState();
  const [study] = useState<Study>(() => getTodayStudy(profile?.categories ?? []));
  const questions = study.questions.slice(0, profile?.daily_questions ?? 1).map((question, i) => ({
    ...question, item_id: String(i),
  }));
  return (
    <ReadingFlow
      passage={study.passage}
      difficulty={study.difficulty}
      questions={questions}
      initialAnswers={[]}
      demo
      submit={(_question, slot, index) => Promise.resolve({ is_correct: questions[slot].answer_index === index })}
      getExplanations={() => Promise.resolve(questions)}
    />
  );
}

type ReadingFlowProps = {
  passage: Passage;
  difficulty?: number;
  questions: QuizQuestion[];
  initialAnswers: StudyAnswer[];
  initiallyCompleted?: boolean;
  demo?: boolean;
  submit: (question: QuizQuestion, slot: number, choice: number) => Promise<{ is_correct: boolean }>;
  getExplanations: () => Promise<Explanation[]>;
  abandon?: () => Promise<void>;
  refresh?: () => void;
  dismiss?: () => void;
  next?: () => void;
};

function ReadingFlow({
  passage, difficulty, questions, initialAnswers, initiallyCompleted, demo,
  submit, getExplanations, abandon, refresh, dismiss, next,
}: ReadingFlowProps) {
  const router = useRouter();
  const firstUnanswered = orderedStudyAnswers(questions, initialAnswers).findIndex((answer) => !answer);
  const [mode, setMode] = useState<Mode>(initiallyCompleted ? 'summary' : initialAnswers.length ? 'quiz' : 'reading');
  const [current, setCurrent] = useState(Math.max(0, firstUnanswered));
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const [answers, setAnswers] = useState<StudyAnswer[]>(initialAnswers);
  const [explanations, setExplanations] = useState<Explanation[] | null>(null);
  const [showResult, setShowResult] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const [confirmAbandon, setConfirmAbandon] = useState(false);
  const submittedChoice = useRef<number | null>(null);
  const inFlight = useRef(false);
  const scrollRef = useRef<ComponentRef<typeof ScrollView>>(null);

  const question = questions[current];
  const isLast = current === questions.length - 1;
  const answered = orderedStudyAnswers(questions, answers);
  const shownAnswer = answered[current];
  const finished = answered.every(Boolean);
  const explanation = explanations?.find((item) => item.item_id === question.item_id);
  const isCorrect = shownAnswer?.is_correct === true;

  const scrollToTop = () => scrollRef.current?.scrollTo({ y: 0, animated: false });

  const handleCheckAnswer = async () => {
    if (selectedIndex === null || inFlight.current || shownAnswer || confirmAbandon) return;
    const choice = submittedChoice.current ?? selectedIndex;
    submittedChoice.current = choice;
    inFlight.current = true;
    setBusy(true);
    setError('');
    try {
      const grade = await submit(question, current, choice);
      setAnswers((previous) => [...previous, { item_id: question.item_id, choice_index: choice, is_correct: grade.is_correct }]);
      submittedChoice.current = null;
      setShowResult(true);
    } catch (reason) {
      setError(predictionError(reason));
      if (reason instanceof ApiError && reason.status === 409) setNeedsRefresh(true);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const goNext = () => {
    setShowResult(false);
    setSelectedIndex(null);
    setError('');
    const remaining = answered.findIndex((answer) => !answer);
    if (remaining === -1) {
      setMode('summary');
    } else {
      setCurrent(remaining);
      setMode('quiz');
    }
    scrollToTop();
  };

  const reviewQuestion = async (index: number) => {
    if ((!finished && !demo) || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setShowResult(false);
    setError('');
    try {
      const items = explanations ?? await getExplanations();
      if (!items.some((item) => item.item_id === questions[index].item_id)) {
        setError('이 문항의 해설을 아직 불러올 수 없어요.');
        return;
      }
      setExplanations(items);
      setCurrent(index);
      setMode('explanation');
      scrollToTop();
    } catch (reason) {
      setError(predictionError(reason));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const skipPassage = async () => {
    if (!abandon || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError('');
    try {
      await abandon();
    } catch (reason) {
      setError(predictionError(reason));
      if (reason instanceof ApiError && reason.status === 409) {
        setConfirmAbandon(false);
        refresh?.();
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const handleFinishStudy = () => {
    dismiss?.();
    if (router.canGoBack()) router.back();
    else router.replace('/');
  };

  const nextLabel = finished || isLast ? '결과 보기' : '다음 문제';

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: brand.cream }}>
      <DecorCircle opacity={0.4} />

      {/* 1. 상단 헤더 */}
      <View className="h-16 flex-row items-center justify-between px-5">
        <BackButton />
        <View className="items-center">
          <Text className="mb-1 text-lg font-black tracking-[2px] text-brand-gold">
            {demo ? '데모 학습' : categoryLabel(passage.category) || '읽기 학습'}
          </Text>
          {difficulty !== undefined && <View
            className="flex-row gap-0.5"
            accessible
            accessibilityLabel={`난이도 5점 만점에 ${difficulty}점`}>
            {Array.from({ length: 5 }, (_, i) => (
              <Star
                key={i}
                size={14}
                color={brand.gold}
                fill={i < difficulty ? brand.gold : 'transparent'}
                strokeWidth={2.5}
              />
            ))}
          </View>}
        </View>
        <View className="w-10" />
      </View>

      {(mode === 'quiz' || mode === 'explanation') && (
        <QuestionProgress total={questions.length} current={current} answered={answered.map(Boolean)} />
      )}

      {/* 2. 본문 카드 */}
      <ScrollView ref={scrollRef} contentContainerClassName="px-5 pb-6 pt-2" className="flex-1">
        <View className="min-h-[440px] rounded-[32px] border border-brand-border bg-white p-6">
          <Animated.View
            key={`${mode}-${current}`}
            entering={mode === 'quiz' ? FadeInRight.duration(250) : FadeIn.duration(250)}>
            {mode === 'reading' && <PassageView passage={passage} />}
            {mode === 'quiz' && (
              <QuizView
                question={question}
                selectedIndex={selectedIndex}
                onSelect={(index) => { if (!inFlight.current && submittedChoice.current === null) setSelectedIndex(index); }}
                disabled={busy || submittedChoice.current !== null}
              />
            )}
            {mode === 'explanation' && explanation && (
              <ExplanationView
                passage={passage}
                question={{ ...question, ...explanation }}
                number={current + 1}
                chosenIndex={shownAnswer?.choice_index ?? null}
                onScrollTo={(y) => scrollRef.current?.scrollTo({ y, animated: true })}
              />
            )}
            {mode === 'summary' && (
              <SummaryView questions={questions} answers={answers} disabled={busy} onReview={(index) => void reviewQuestion(index)} />
            )}
          </Animated.View>
        </View>
      </ScrollView>

      {/* 3. 하단 액션 버튼 (화면 아래 고정) */}
      <View className="px-5 pb-3 pt-2">
        {!!error && <Text accessibilityRole="alert" className="mb-2 text-sm font-semibold text-brand-danger">{error}</Text>}
        {abandon && !finished && !needsRefresh && (mode === 'reading' || mode === 'quiz') && (
          <View className="mb-2 gap-2">
            {confirmAbandon ? (
              <>
                <Text className="text-center text-sm text-brand-muted">제출한 답안은 기록에 남아요. 다음 지문으로 넘어갈까요?</Text>
                <PrimaryButton label="이 지문 건너뛰기 확인" variant="outline" onPress={() => void skipPassage()} disabled={busy} />
                <PrimaryButton label="계속 풀기" variant="outline" onPress={() => { setConfirmAbandon(false); setError(''); }} disabled={busy} />
              </>
            ) : (
              <PrimaryButton label="지문 건너뛰기" variant="outline" onPress={() => { setConfirmAbandon(true); setError(''); }} disabled={busy} />
            )}
          </View>
        )}
        {mode === 'reading' && !confirmAbandon && (
          <PrimaryButton label="읽기 완료" onPress={() => setMode('quiz')} />
        )}
        {mode === 'quiz' && !confirmAbandon && (
          <PrimaryButton
            label={needsRefresh ? '학습 다시 불러오기' : busy ? '채점 중…' : error ? '같은 답안 다시 보내기' : '정답 확인'}
            onPress={() => needsRefresh ? refresh?.() : void handleCheckAnswer()}
            disabled={busy || (!needsRefresh && (selectedIndex === null || !!shownAnswer))}
          />
        )}
        {mode === 'explanation' &&
          (finished ? (
            <PrimaryButton label="결과로 돌아가기" onPress={() => setMode('summary')} />
          ) : (
            <PrimaryButton label={nextLabel} onPress={goNext} />
          ))}
        {mode === 'summary' && (
          <View className="gap-2">
            <PrimaryButton label="학습 완료" onPress={handleFinishStudy} disabled={busy} />
            {next && <PrimaryButton label="다음 지문 읽기" variant="outline" onPress={next} disabled={busy} />}
          </View>
        )}
      </View>

      {/* 4. 결과 모달 */}
      <Modal
        visible={showResult}
        transparent
        animationType="fade"
        statusBarTranslucent
        onRequestClose={goNext}>
        <View className="flex-1 items-center justify-center bg-brand-ink/60 p-6">
          <View className="w-full max-w-sm items-center rounded-[36px] border border-brand-border bg-white p-8">
            <Image
              source={
                isCorrect
                  ? require('@/assets/images/result-ok.png')
                  : require('@/assets/images/result-no.png')
              }
              style={{ width: 140, height: 140, marginBottom: 16 }}
              contentFit="contain"
              accessibilityLabel={isCorrect ? '정답' : '오답'}
            />
            <Text
              className={`mb-8 text-3xl font-black tracking-tighter ${isCorrect ? 'text-brand-gold' : 'text-red-400'}`}>
              {isCorrect ? '정답!' : '오답'}
            </Text>

            <View className="w-full gap-3">
              {(demo || finished) && <PrimaryButton label="해설 보기" onPress={() => { if (finished) setMode('summary'); void reviewQuestion(current); }} disabled={busy} />}
              <PrimaryButton label={nextLabel} variant={demo || finished ? 'outline' : 'solid'} onPress={goNext} />
              {!demo && !finished && <Text className="text-center text-sm text-brand-muted">모든 문항을 풀면 해설을 볼 수 있어요.</Text>}
            </View>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
}

// 문항 진행 표시: 푼 문항은 정답/오답 색, 지금 문항은 금색 테두리
function QuestionProgress({
  total,
  current,
  answered,
}: {
  total: number;
  current: number;
  answered: boolean[];
}) {
  return (
    <View
      className="flex-row items-center justify-center gap-2 pb-1"
      accessible
      accessibilityLabel={`${total}문제 중 ${current + 1}번째`}>
      {Array.from({ length: total }, (_, i) => {
        const active = i === current;
        return (
          <View
            key={i}
            className={`h-1.5 rounded-full ${active ? 'w-8' : 'w-4'} ${
              answered[i] ? 'bg-brand-gold' : active ? 'bg-brand-gold/50' : 'bg-brand-line'
            }`}
          />
        );
      })}
      <Text className="ml-1 text-xs font-bold text-brand-muted">
        {current + 1} / {total}
      </Text>
    </View>
  );
}

// 근거 문장의 위치를 문단별 [시작, 끝) 범위로 바꾼다. 근거가 문단을 넘어가도 처리된다.
function splitWithHighlight(body: string, highlight?: string) {
  const start = highlight ? body.indexOf(highlight) : -1;
  const end = start < 0 ? -1 : start + (highlight?.length ?? 0);
  let offset = 0;
  return body.split('\n\n').map((text) => {
    const from = offset;
    offset += text.length + 2;
    if (start < 0 || end <= from || start >= from + text.length) return { text, range: null };
    return {
      text,
      range: [Math.max(start - from, 0), Math.min(end - from, text.length)] as const,
    };
  });
}

function PassageView({
  passage,
  highlight,
  onHighlightLayout,
}: {
  passage: Passage;
  highlight?: string;
  onHighlightLayout?: (y: number) => void;
}) {
  const paragraphs = splitWithHighlight(passage.body, highlight);
  const firstHighlighted = paragraphs.findIndex((p) => p.range);
  const hasSourceLink = /^https?:\/\//i.test(passage.source_url);
  const publicLicense = passage.license === 'KOGL-1';

  return (
    <View className="gap-6">
      <Text
        lineBreakStrategyIOS="hangul-word"
        className="text-xl font-black leading-8 text-brand-ink">
        {passage.title}
      </Text>

      {paragraphs.map(({ text, range }, index) => (
        <Text
          key={index}
          onLayout={
            index === firstHighlighted && onHighlightLayout
              ? (e) => onHighlightLayout(e.nativeEvent.layout.y)
              : undefined
          }
          lineBreakStrategyIOS="hangul-word"
          className="text-[17px] font-medium leading-[31px] text-brand-body">
          {range ? (
            <>
              {text.slice(0, range[0])}
              <Text className="font-bold text-brand-ink" style={{ backgroundColor: HIGHLIGHT_BG }}>
                {text.slice(range[0], range[1])}
              </Text>
              {text.slice(range[1])}
            </>
          ) : (
            text
          )}
        </Text>
      ))}

      {/* 출처 및 저작권 표시 (공공누리 제1유형: 출처표시) */}
      <View className="mt-2 gap-2">
        {!!passage.source && <Pressable
          accessibilityRole="link"
          disabled={!hasSourceLink}
          onPress={() => Linking.openURL(passage.source_url)}
          className="flex-row items-center gap-2 px-1 active:opacity-60">
          <Text className="flex-1 text-xs leading-5 text-brand-muted">출처: {passage.source}</Text>
          {hasSourceLink && <ExternalLink size={14} color={brand.muted} />}
        </Pressable>}
        {publicLicense ? <Pressable
          accessibilityRole="link"
          onPress={() => Linking.openURL(KOGL_TYPE1_URL)}
          className="flex-row items-center gap-3 rounded-2xl border border-brand-border bg-brand-cream px-4 py-3 active:bg-brand-sand">
          <View className="rounded-md bg-brand-ink px-2 py-1">
            <Text className="text-[11px] font-black text-white">공공누리 제1유형</Text>
          </View>
          <Text className="flex-1 text-xs leading-5 text-brand-muted">
            본 저작물은 &quot;공공누리&quot; 제1유형:출처표시 조건에 따라 이용할 수 있습니다.
          </Text>
          <ExternalLink size={14} color={brand.muted} />
        </Pressable> : !!passage.license && <Text className="text-xs text-brand-muted">이용 조건: {passage.license}</Text>}
      </View>
    </View>
  );
}

function QuizView({
  question,
  selectedIndex,
  onSelect,
  disabled,
}: {
  question: QuizQuestion;
  selectedIndex: number | null;
  onSelect: (index: number) => void;
  disabled: boolean;
}) {
  return (
    <View className="gap-8">
      <NutBubble tone="sand">
        <Text
          lineBreakStrategyIOS="hangul-word"
          className="text-[17px] font-bold leading-7 text-brand-ink">
          {question.stem}
        </Text>
      </NutBubble>

      <View className="gap-3" accessibilityRole="radiogroup">
        {question.options.map((option, index) => {
          const selected = selectedIndex === index;
          return (
            <Pressable
              key={index}
              accessibilityRole="radio"
              accessibilityState={{ selected, disabled }}
              disabled={disabled}
              onPress={() => onSelect(index)}
              className={`rounded-3xl border-2 px-5 py-4 ${
                selected
                  ? 'border-brand-gold bg-brand-gold/5'
                  : 'border-brand-line bg-white active:bg-brand-cream'
              }`}>
              <Text
                lineBreakStrategyIOS="hangul-word"
                className={`text-base font-bold leading-6 ${selected ? 'text-brand-ink' : 'text-brand-muted'}`}>
                {option}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

function SectionTitle({ children }: { children: string }) {
  return <Text className="mb-2 text-sm font-black text-brand-gold">{children}</Text>;
}

function ExplanationView({
  passage,
  question,
  number,
  chosenIndex,
  onScrollTo,
}: {
  passage: Passage;
  question: QuizQuestion & Explanation;
  number: number;
  chosenIndex: number | null;
  onScrollTo: (y: number) => void;
}) {
  const [showPassage, setShowPassage] = useState(false);
  const { profile } = useAppState();
  const [showOthers, setShowOthers] = useState(profile?.feedback === 'detailed');
  const correct = chosenIndex === question.answer_index;
  const chosenWhy = chosenIndex === null ? null : whyWrong(question, chosenIndex);
  const others = question.distractors.filter((d) => d.option_index !== chosenIndex);

  // 지문 안에서 근거 문장 위치 보기
  if (showPassage) {
    return (
      <View className="gap-5">
        <Pressable
          accessibilityRole="button"
          onPress={() => {
            setShowPassage(false);
            onScrollTo(0);
          }}
          className="flex-row items-center gap-1 self-start rounded-full bg-brand-sand px-3 py-2 active:opacity-70">
          <ChevronLeft size={16} color={brand.ink} />
          <Text className="text-sm font-bold text-brand-ink">해설로 돌아가기</Text>
        </Pressable>
        <PassageView
          passage={passage}
          highlight={question.evidence}
          // y는 지문 블록 안의 위치라 그 위의 여백·버튼 줄만큼 더하고, 위쪽에 조금 여유를 둔다
          onHighlightLayout={(y) => onScrollTo(Math.max(y + PEEK_TOP_OFFSET - 60, 0))}
        />
      </View>
    );
  }

  return (
    <View className="gap-7">
      <View>
        <View className="mb-3 flex-row items-center gap-2">
          <Lightbulb size={20} color={brand.gold} strokeWidth={2.5} />
          <Text className="text-sm font-black tracking-[1px] text-brand-gold">
            {number}번 해설{question.skill ? ` · ${SKILL_LABELS[question.skill]}` : ''}
          </Text>
        </View>
        <Text
          lineBreakStrategyIOS="hangul-word"
          className="text-lg font-black leading-7 text-brand-ink">
          {question.stem}
        </Text>
      </View>

      {/* 선택지: 정답과 내가 고른 답 표시 */}
      <View className="gap-2">
        {question.options.map((option, index) => {
          const isAnswer = index === question.answer_index;
          const isChosen = index === chosenIndex;
          const tone = isAnswer
            ? 'border-brand-gold bg-brand-gold/10'
            : isChosen
              ? 'border-brand-danger bg-red-50'
              : 'border-brand-line bg-white';
          return (
            <View
              key={index}
              className={`flex-row items-start gap-3 rounded-2xl border-2 px-4 py-3 ${tone}`}
              accessible
              accessibilityLabel={`${option}${isAnswer ? ', 정답' : ''}${isChosen ? ', 내가 고른 답' : ''}`}>
              <View className="mt-0.5 h-5 w-5 items-center justify-center">
                {isAnswer ? (
                  <Check size={18} color={brand['gold-deep']} strokeWidth={3} />
                ) : isChosen ? (
                  <X size={18} color={brand.danger} strokeWidth={3} />
                ) : null}
              </View>
              <View className="flex-1">
                <Text
                  lineBreakStrategyIOS="hangul-word"
                  className={`text-[15px] leading-6 ${isAnswer || isChosen ? 'font-bold text-brand-ink' : 'text-brand-muted'}`}>
                  {option}
                </Text>
                {(isAnswer || isChosen) && (
                  <Text
                    className={`mt-1 text-xs font-black ${isAnswer ? 'text-brand-gold-deep' : 'text-brand-danger'}`}>
                    {isAnswer && isChosen ? '정답 · 내가 고른 답' : isAnswer ? '정답' : '내가 고른 답'}
                  </Text>
                )}
              </View>
            </View>
          );
        })}
      </View>

      {/* 틀렸을 때: 고른 선택지가 왜 틀렸는지 먼저 */}
      {!correct && chosenWhy && (
        <View className="rounded-2xl bg-red-50 p-4">
          <Text className="mb-1 text-sm font-black text-brand-danger">내가 고른 답이 틀린 이유</Text>
          <Text
            lineBreakStrategyIOS="hangul-word"
            className="text-[15px] font-medium leading-6 text-brand-body">
            {chosenWhy}
          </Text>
        </View>
      )}

      <View>
        <SectionTitle>정답 해설</SectionTitle>
        <Text
          lineBreakStrategyIOS="hangul-word"
          className="text-base font-medium leading-7 text-brand-body">
          {question.explanation}
        </Text>
      </View>

      {/* 근거 문장 */}
      <View>
        <SectionTitle>지문 속 근거</SectionTitle>
        <View className="flex-row gap-3 rounded-2xl bg-brand-sand p-4">
          <Quote size={16} color={brand.gold} />
          <Text
            lineBreakStrategyIOS="hangul-word"
            className="flex-1 text-[15px] font-medium leading-6 text-brand-ink">
            {question.evidence}
          </Text>
        </View>
        <Pressable
          accessibilityRole="button"
          onPress={() => setShowPassage(true)}
          className="mt-3 self-start rounded-full border border-brand-border px-4 py-2 active:bg-brand-sand">
          <Text className="text-sm font-bold text-brand-muted">지문에서 위치 보기</Text>
        </Pressable>
      </View>

      {/* 나머지 오답 설명 (접어 둠) */}
      {others.length > 0 && (
        <View>
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ expanded: showOthers }}
            onPress={() => setShowOthers((v) => !v)}
            className="flex-row items-center gap-1 py-1 active:opacity-60">
            <Text className="text-sm font-black text-brand-muted">
              {correct ? '오답 선택지 설명' : '다른 오답 선택지 설명'}
            </Text>
            {showOthers ? (
              <ChevronUp size={16} color={brand.muted} />
            ) : (
              <ChevronDown size={16} color={brand.muted} />
            )}
          </Pressable>
          {showOthers && (
            <View className="mt-3 gap-4">
              {others.map((d) => (
                <View key={d.option_index} className="border-l-2 border-brand-line pl-3">
                  <Text
                    lineBreakStrategyIOS="hangul-word"
                    className="mb-1 text-sm font-bold leading-5 text-brand-ink">
                    {question.options[d.option_index]}
                  </Text>
                  <Text
                    lineBreakStrategyIOS="hangul-word"
                    className="text-sm leading-6 text-brand-body">
                    {d.why_wrong}
                  </Text>
                </View>
              ))}
            </View>
          )}
        </View>
      )}
    </View>
  );
}

function SummaryView({
  questions,
  answers,
  onReview,
  disabled,
}: {
  questions: QuizQuestion[];
  answers: StudyAnswer[];
  onReview: (index: number) => void;
  disabled: boolean;
}) {
  const correct = new Set(answers.filter((answer) => answer.is_correct).map((answer) => answer.item_id));

  return (
    <View className="gap-6">
      <View className="items-center gap-2 pt-2">
        <Image
          source={require('@/assets/images/result-ok.png')}
          style={{ width: 110, height: 110 }}
          contentFit="contain"
          accessible={false}
        />
        <Text className="text-2xl font-black text-brand-ink">오늘의 학습 결과</Text>
        <Text className="text-base font-bold text-brand-muted">
          {questions.length}문제 중 <Text className="text-brand-gold">{correct.size}문제</Text>{' '}
          맞혔어요
        </Text>
      </View>

      <View className="gap-2">
        {questions.map((q, i) => {
          const ok = correct.has(q.item_id);
          return (
            <Pressable
              key={q.item_id}
              accessibilityRole="button"
              accessibilityLabel={`${i + 1}번 ${ok ? '정답' : '오답'}, 해설 다시 보기`}
              disabled={disabled}
              onPress={() => onReview(i)}
              className="flex-row items-center gap-3 rounded-2xl border border-brand-border px-4 py-3 active:bg-brand-cream">
              <View
                className={`h-8 w-8 items-center justify-center rounded-full ${ok ? 'bg-brand-gold' : 'bg-brand-danger'}`}>
                {ok ? (
                  <Check size={16} color="white" strokeWidth={3} />
                ) : (
                  <X size={16} color="white" strokeWidth={3} />
                )}
              </View>
              <View className="flex-1">
                <Text className="text-xs font-black text-brand-muted">
                  {i + 1}번
                </Text>
                <Text numberOfLines={1} className="text-[15px] font-bold text-brand-ink">
                  {q.stem}
                </Text>
              </View>
              <Text className="text-xs font-bold text-brand-faint">해설</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}
