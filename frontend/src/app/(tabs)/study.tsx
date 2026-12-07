import { Image } from 'expo-image';
import { useRouter } from 'expo-router';
import { ChevronRight } from 'lucide-react-native';
import { useEffect } from 'react';
import { Pressable, Text, View } from 'react-native';
import Animated, {
  Easing,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withRepeat,
  withSequence,
  withTiming,
} from 'react-native-reanimated';
import { SafeAreaView } from 'react-native-safe-area-context';

import { NutAvatar } from '@/components/NutAvatar';
import { useAuth } from '@/lib/auth';
import { DecorCircle } from '@/components/DecorCircle';
import { PrimaryButton } from '@/components/PrimaryButton';
import { brand } from '@/constants/brand';
import { GOAL_LABELS, readingStreak, todayKey, useAppState } from '@/lib/app-state';
import { PREDICTION_DEMO } from '@/lib/prediction';
import { usePredictionAnalytics } from '@/lib/use-prediction-analytics';

export default function DashboardScreen() {
  const router = useRouter();
  const { studyDone: demoDone, profile, studiedDays } = useAppState();
  const { user } = useAuth();
  const { report, error, retry } = usePredictionAnalytics();
  const day = report?.weekly.days.find((entry) => entry.date === todayKey());
  const goal = report?.daily_goal ?? profile?.daily_questions;
  const studyDone = PREDICTION_DEMO ? demoDone : day !== undefined && goal !== undefined && day.first_attempts >= goal;
  const streak = PREDICTION_DEMO ? readingStreak(studiedDays) : report?.weekly.streak_days;

  const dateString = new Date().toLocaleDateString('ko-KR', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
    timeZone: 'Asia/Seoul',
  });

  // 너트가 위아래로 천천히 떠다니는 모션 (모션 줄이기 설정이면 멈춤)
  const reduceMotion = useReducedMotion();
  const floatY = useSharedValue(0);
  useEffect(() => {
    if (reduceMotion) return;
    const ease = Easing.inOut(Easing.ease);
    floatY.set(
      withRepeat(
        withSequence(
          withTiming(-10, { duration: 2000, easing: ease }),
          withTiming(0, { duration: 2000, easing: ease })
        ),
        -1
      )
    );
  }, [floatY, reduceMotion]);
  const floatStyle = useAnimatedStyle(() => ({ transform: [{ translateY: floatY.get() }] }));

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: brand.cream }}>
      <DecorCircle opacity={0.5} />

      {/* 1. 날짜 · 연속 학습 */}
      <View className="flex-row items-center justify-between px-6 pt-4">
        <Text className="text-sm font-bold text-brand-muted">{dateString}</Text>
        <View className="flex-row items-center gap-1">
          <Text className="text-sm font-bold text-brand-muted">
            연속 학습: <Text className="text-brand-gold">{streak === undefined ? '—' : `${streak} 일`}</Text>
          </Text>
          <ChevronRight size={16} color={brand.muted} />
        </View>
      </View>

      {/* 2. 요일별 학습 상태 */}
      <View className="mt-5 items-center px-6">
        <Image
          source={
            studyDone
              ? require('@/assets/images/week-after.png')
              : require('@/assets/images/week-before.png')
          }
          style={{ width: '100%', maxWidth: 500, aspectRatio: 1124 / 224 }}
          contentFit="contain"
          accessibilityLabel="이번 주 학습 상태"
        />
      </View>

      {/* 3. 캐릭터 · 시작 버튼 */}
      <View className="flex-1 items-center justify-center px-6 pb-8">
        <Animated.View style={[{ width: 200, height: 200, marginBottom: 32 }, floatStyle]}>
          <NutAvatar equipped={user?.equipped} size={200} />
        </Animated.View>

        <Text className="mb-8 text-xl font-black tracking-tight text-brand-ink">
          {PREDICTION_DEMO ? '데모 학습' : studyDone ? '오늘의 학습 목표를 달성했어요!' : '오늘의 학습을 시작할까요?'}
        </Text>

        {profile && <Text style={{color:brand.muted,textAlign:'center',marginBottom:20,lineHeight:23}}>
          나의 목표 · {GOAL_LABELS[profile.goal]}{"\n"}
          {!PREDICTION_DEMO && day ? `오늘 ${day.first_attempts} / ${goal ?? '—'}문제` : `하루 목표 ${goal ?? '—'}문제`}
        </Text>}
        {!!error && (
          <Pressable accessibilityRole="button" onPress={retry} accessibilityLabel="성장 기록 다시 불러오기">
            <Text className="mb-3 text-center text-sm text-brand-danger">{error}</Text>
          </Pressable>
        )}
        <PrimaryButton
          label={studyDone ? '추가 학습하기' : '학습 시작하기'}
          onPress={() => router.push('/reading')}
          className="px-16"
        />
      </View>
    </SafeAreaView>
  );
}
