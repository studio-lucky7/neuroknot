import { Image } from 'expo-image';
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
import { useRef, useState, type ComponentRef } from 'react';
import { Alert, Linking, Modal, Pressable, ScrollView, Text, View } from 'react-native';
import Animated, { FadeIn, FadeInRight } from 'react-native-reanimated';
import { SafeAreaView } from 'react-native-safe-area-context';

import { BackButton } from '@/components/BackButton';
import { DecorCircle } from '@/components/DecorCircle';
import { NutBubble } from '@/components/NutBubble';
import { PrimaryButton } from '@/components/PrimaryButton';
import { brand } from '@/constants/brand';
import { categoryLabel } from '@/constants/categories';
import { useAppState } from '@/lib/app-state';
import {
  getTodayStudy,
  SKILL_LABELS,
  whyWrong,
  type Passage,
  type Question,
  type Study,
} from '@/lib/study';

const KOGL_TYPE1_URL = 'https://www.kogl.or.kr/info/licenseType1.do';
const HIGHLIGHT_BG = 'rgba(255, 184, 0, 0.28)';
// 근거 위치 보기에서 지문 블록이 스크롤 영역 맨 위로부터 떨어진 거리 (위 여백 8 + 카드 안쪽 24 + 돌아가기 버튼 36 + 간격 20)
const PEEK_TOP_OFFSET = 88;

// reading: 지문 읽기 → quiz: 문제 풀기 → explanation: 해설 → (다음 문제) → summary: 결과
type Mode = 'reading' | 'quiz' | 'explanation' | 'summary';

export default function ReadingScreen() {
  const router = useRouter();
  const { profile, markStudyDone } = useAppState();
  // 화면을 연 동안에는 지문이 바뀌지 않도록 처음 한 번만 고른다
  const [study] = useState<Study>(() => {
    const today = getTodayStudy(profile?.categories ?? []);
    return { ...today, questions: today.questions.slice(0, profile?.daily_questions ?? 1) };
  });
  const { passage, questions } = study;

  const [mode, setMode] = useState<Mode>('reading');
  const [current, setCurrent] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  // 문항마다 처음 고른 답 (다시 풀기 없음: 첫 응답이 실력 추정에 쓰인다)
  const [answers, setAnswers] = useState<(number | null)[]>(() => questions.map(() => null));
  const [showResult, setShowResult] = useState(false);
  const scrollRef = useRef<ComponentRef<typeof ScrollView>>(null);

  const question = questions[current];
  const isLast = current === questions.length - 1;
  const finished = answers.every((a) => a !== null);
  const isCorrect = answers[current] === question.answer_index;

  const scrollToTop = () => scrollRef.current?.scrollTo({ y: 0, animated: false });

  // 채점은 백엔드 연동 후 서버에서 (정답을 앱으로 내려보내지 않도록)
  const handleCheckAnswer = () => {
    if (selectedIndex === null) return;
    setAnswers((prev) => prev.map((a, i) => (i === current ? selectedIndex : a)));
    setShowResult(true);
  };

  const openExplanation = () => {
    setShowResult(false);
    setMode('explanation');
    scrollToTop();
  };

  const goNext = () => {
    setShowResult(false);
    setSelectedIndex(null);
    if (isLast) {
      setMode('summary');
    } else {
      setCurrent(current + 1);
      setMode('quiz');
    }
    scrollToTop();
  };

  const reviewQuestion = (index: number) => {
    setCurrent(index);
    setMode('explanation');
    scrollToTop();
  };

  // 학습 완료 기록 후 학습 탭으로 복귀
  const handleFinishStudy = async () => {
    try { await markStudyDone(); } catch { Alert.alert("저장하지 못했어요", "연결을 확인하고 학습 완료를 다시 눌러 주세요."); return; }
    if (router.canGoBack()) router.back();
    else router.replace('/');
  };

  const nextLabel = isLast ? '결과 보기' : '다음 문제';

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: brand.cream }}>
      <DecorCircle opacity={0.4} />

      {/* 1. 상단 헤더 */}
      <View className="h-16 flex-row items-center justify-between px-5">
        <BackButton />
        <View className="items-center">
          <Text className="mb-1 text-lg font-black tracking-[2px] text-brand-gold">
            {categoryLabel(passage.category)}
          </Text>
          <View
            className="flex-row gap-0.5"
            accessible
            accessibilityLabel={`난이도 5점 만점에 ${study.difficulty}점`}>
            {Array.from({ length: 5 }, (_, i) => (
              <Star
                key={i}
                size={14}
                color={brand.gold}
                fill={i < study.difficulty ? brand.gold : 'transparent'}
                strokeWidth={2.5}
              />
            ))}
          </View>
        </View>
        <View className="w-10" />
      </View>

      {(mode === 'quiz' || mode === 'explanation') && (
        <QuestionProgress total={questions.length} current={current} answers={answers} />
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
                onSelect={setSelectedIndex}
              />
            )}
            {mode === 'explanation' && (
              <ExplanationView
                passage={passage}
                question={question}
                number={current + 1}
                chosenIndex={answers[current]}
                onScrollTo={(y) => scrollRef.current?.scrollTo({ y, animated: true })}
              />
            )}
            {mode === 'summary' && (
              <SummaryView questions={questions} answers={answers} onReview={reviewQuestion} />
            )}
          </Animated.View>
        </View>
      </ScrollView>

      {/* 3. 하단 액션 버튼 (화면 아래 고정) */}
      <View className="px-5 pb-3 pt-2">
        {mode === 'reading' && (
          <PrimaryButton label="읽기 완료" onPress={() => setMode('quiz')} />
        )}
        {mode === 'quiz' && (
          <PrimaryButton
            label="정답 확인"
            onPress={handleCheckAnswer}
            disabled={selectedIndex === null}
          />
        )}
        {mode === 'explanation' &&
          (finished ? (
            <PrimaryButton label="결과로 돌아가기" onPress={() => setMode('summary')} />
          ) : (
            <PrimaryButton label={nextLabel} onPress={goNext} />
          ))}
        {mode === 'summary' && <PrimaryButton label="학습 완료" onPress={handleFinishStudy} />}
      </View>

      {/* 4. 결과 모달 */}
      <Modal
        visible={showResult}
        transparent
        animationType="fade"
        statusBarTranslucent
        onRequestClose={openExplanation}>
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
              <PrimaryButton label="해설 보기" onPress={openExplanation} />
              {/* 틀렸을 때는 해설을 보고 넘어가게 한다 */}
              {isCorrect && <PrimaryButton label={nextLabel} variant="outline" onPress={goNext} />}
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
  answers,
}: {
  total: number;
  current: number;
  answers: (number | null)[];
}) {
  return (
    <View
      className="flex-row items-center justify-center gap-2 pb-1"
      accessible
      accessibilityLabel={`${total}문제 중 ${current + 1}번째`}>
      {Array.from({ length: total }, (_, i) => {
        const active = i === current;
        const answered = answers[i] !== null;
        return (
          <View
            key={i}
            className={`h-1.5 rounded-full ${active ? 'w-8' : 'w-4'} ${
              answered ? 'bg-brand-gold' : active ? 'bg-brand-gold/50' : 'bg-brand-line'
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
        <Pressable
          accessibilityRole="link"
          onPress={() => Linking.openURL(passage.source_url)}
          className="flex-row items-center gap-2 px-1 active:opacity-60">
          <Text className="flex-1 text-xs leading-5 text-brand-muted">출처: {passage.source}</Text>
          <ExternalLink size={14} color={brand.muted} />
        </Pressable>
        <Pressable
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
        </Pressable>
      </View>
    </View>
  );
}

function QuizView({
  question,
  selectedIndex,
  onSelect,
}: {
  question: Question;
  selectedIndex: number | null;
  onSelect: (index: number) => void;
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
              accessibilityState={{ selected }}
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
  question: Question;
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
            {number}번 해설 · {SKILL_LABELS[question.skill]}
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
}: {
  questions: Question[];
  answers: (number | null)[];
  onReview: (index: number) => void;
}) {
  const correctCount = questions.filter((q, i) => answers[i] === q.answer_index).length;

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
          {questions.length}문제 중 <Text className="text-brand-gold">{correctCount}문제</Text>{' '}
          맞혔어요
        </Text>
      </View>

      <View className="gap-2">
        {questions.map((q, i) => {
          const ok = answers[i] === q.answer_index;
          return (
            <Pressable
              key={i}
              accessibilityRole="button"
              accessibilityLabel={`${i + 1}번 ${SKILL_LABELS[q.skill]}, ${ok ? '정답' : '오답'}, 해설 다시 보기`}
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
                  {i + 1}번 · {SKILL_LABELS[q.skill]}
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
