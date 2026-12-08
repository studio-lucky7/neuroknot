import { NutAvatar } from '@/components/NutAvatar';
import { useAuth } from '@/lib/auth';
import { Image } from 'expo-image';
import { useRouter } from 'expo-router';
import { ChevronRight, Settings, SlidersHorizontal } from 'lucide-react-native';
import { useState } from 'react';
import { Pressable, ScrollView, Text, View } from 'react-native';
import Svg, {
  Circle,
  Defs,
  Line,
  LinearGradient,
  Path,
  Stop,
  Text as SvgText,
} from 'react-native-svg';
import { SafeAreaView } from 'react-native-safe-area-context';

import { brand } from '@/constants/brand';
import { categoryLabel } from '@/constants/categories';
import { levelLabel } from '@/constants/levels';
import { GOAL_LABELS, readingStreak, useAppState } from '@/lib/app-state';
import { PrimaryButton } from '@/components/PrimaryButton';
import { PREDICTION_DEMO } from '@/lib/prediction';
import { SKILL_LABELS, type Skill } from '@/lib/study';
import { usePredictionAnalytics } from '@/lib/use-prediction-analytics';

const DEMO_WEEKLY_TOTAL_DATA = [
  { day: 'SUN', count: 40 },
  { day: 'MON', count: 0 },
  { day: 'TUE', count: 0 },
  { day: 'WED', count: 0 },
  { day: 'THU', count: 0 },
  { day: 'FRI', count: 0 },
  { day: 'SAT', count: 0 },
];

export default function ProfileScreen() {
  const router = useRouter();
  const { user } = useAuth();
  const { profile, studiedDays } = useAppState();
  const { report, error, retry } = usePredictionAnalytics();
  const streak = PREDICTION_DEMO ? readingStreak(studiedDays) : report?.weekly.streak_days;
  const chart = PREDICTION_DEMO ? DEMO_WEEKLY_TOTAL_DATA : report?.weekly.days.map((entry) => ({
    day: new Date(`${entry.date}T12:00:00Z`).toLocaleDateString('ko-KR', { weekday: 'short', timeZone: 'UTC' }),
    count: entry.first_attempts,
  }));

  return (
    <SafeAreaView edges={['top']} style={{ flex: 1, backgroundColor: brand.cream }}>
      <ScrollView contentContainerClassName="gap-4 px-5 pb-10 pt-6">
        {/* 1. 프로필 헤더 */}
        <View className="mb-2 flex-row items-center gap-5">
          <View className="h-24 w-24 items-center justify-center overflow-hidden rounded-full border-2 border-brand-border bg-white">
            <NutAvatar equipped={user?.equipped} size={86} />
          </View>
          <View className="flex-1 gap-2">
            <View className="flex-row items-center gap-2">
              <Text className="text-xl font-black text-brand-ink">{user?.email.split('@')[0]} 님</Text>
              {profile && (
                <View className="rounded-full bg-brand-gold px-3 py-1">
                  <Text className="text-[11px] font-black tracking-tighter text-white">
                    {levelLabel(profile.level)}
                  </Text>
                </View>
              )}
            </View>
            <Pressable
              accessibilityRole="button"
              onPress={() => router.push('/settings')}
              className="flex-row items-center gap-1.5 self-start py-1">
              <Text className="text-[15px] font-bold text-brand-muted">설정</Text>
              <Settings size={17} color={brand.muted} />
            </Pressable>
          </View>
        </View>

        {profile && <View style={{backgroundColor:'white',borderRadius:24,padding:22,gap:10}}><Text style={{fontSize:17,fontWeight:'800',color:brand.ink}}>나의 읽기 취향</Text><Text style={{color:brand.body}}>{GOAL_LABELS[profile.goal]} · 하루 {profile.daily_questions}문제</Text><Text style={{color:brand.muted}}>해설은 {profile.feedback==='detailed'?'선택지별로 자세히':'핵심부터 간단히'}</Text><Pressable accessibilityRole="button" onPress={()=>router.push('/preferences')}><Text style={{color:'#A66A1F',fontWeight:'800',paddingVertical:6}}>읽기 취향 수정하기</Text></Pressable></View>}
        {/* 2. 카테고리 */}
        <View className="rounded-[28px] border border-brand-border bg-white p-6">
          <View className="mb-5 flex-row items-center justify-between">
            <Text className="text-[15px] font-black text-brand-ink">카테고리</Text>
            <View className="flex-row items-center gap-1">
              <Text className="text-xs font-black text-brand-muted">필터</Text>
              <SlidersHorizontal size={13} color={brand.muted} />
            </View>
          </View>
          <View className="flex-row flex-wrap gap-2">
            {(profile?.categories ?? []).map((id) => (
              <View key={id} className="rounded-full border border-brand-line bg-white px-4 py-2">
                <Text className="text-sm font-bold text-brand-muted">{categoryLabel(id)}</Text>
              </View>
            ))}
          </View>
        </View>

        {/* 3. 연속 학습 · 구독 */}
        <View className="flex-row gap-4">
          <StatCard title="연속 학습" value={streak} />
          <StatCard
            title={PREDICTION_DEMO ? '학습한 날' : '완료한 지문'}
            value={PREDICTION_DEMO ? studiedDays.length : report?.summary.completed_sessions}
            unit={PREDICTION_DEMO ? '일' : '편'}
          />
        </View>

        {/* 4. 주간 활동 차트 */}
        <View className="rounded-[32px] border border-brand-border bg-white px-4 py-6">
          <Text className="mb-4 px-2 text-[15px] font-black text-brand-ink">
            {PREDICTION_DEMO ? '데모 주간 학습량' : '주간 풀이 문항 수'}
          </Text>
          {chart && <WeeklyChart data={chart} />}
          {!chart && !error && <Text className="text-sm text-brand-muted">성장 기록을 불러오는 중이에요…</Text>}
          {!!error && (
            <>
              <Text accessibilityRole="alert" className="mb-3 text-sm text-brand-danger">{error}</Text>
              <PrimaryButton label="성장 기록 다시 불러오기" onPress={retry} variant="outline" />
            </>
          )}
        </View>
        {report && (
          <View className="gap-3 rounded-[28px] border border-brand-border bg-white p-6">
            <Text className="text-[15px] font-black text-brand-ink">스킬별 학습 기록</Text>
            {(Object.keys(SKILL_LABELS) as Skill[]).map((skill) => {
              const metric = report.skills[skill];
              const trend = metric.trend === 'up' ? '향상' : metric.trend === 'down' ? '하락' : '유지';
              return (
                <Text key={skill} className="text-sm text-brand-muted">
                  {SKILL_LABELS[skill]} · {metric.attempts}문제 · {metric.status === 'observed' && metric.trend ? trend : '기록이 더 필요해요'}
                </Text>
              );
            })}
          </View>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

function StatCard({ title, value, unit = '일' }: { title: string; value?: number; unit?: '일' | '편' }) {
  return (
    <View className="flex-1 justify-between gap-4 rounded-[28px] border border-brand-border bg-white p-5">
      <View className="flex-row items-center justify-between">
        <Text className="text-[14px] font-black text-brand-ink">{title}</Text>
        <ChevronRight size={18} color={brand.faint} />
      </View>
      <Text className="self-end text-[25px] font-black tracking-tighter text-brand-gold">
        {value === undefined ? '—' : `${value} ${unit}`}
      </Text>
    </View>
  );
}

const CHART_HEIGHT = 210;
const PAD = { top: 14, right: 14, bottom: 30, left: 36 };

function WeeklyChart({ data }: { data: { day: string; count: number }[] }) {
  const [width, setWidth] = useState(0);
  const innerWidth = Math.max(width - PAD.left - PAD.right, 0);
  const innerHeight = CHART_HEIGHT - PAD.top - PAD.bottom;
  const baseline = PAD.top + innerHeight;
  const step = innerWidth / Math.max(1, data.length - 1);
  const maximum = Math.max(2, Math.ceil(Math.max(...data.map((entry) => entry.count)) / 2) * 2);
  const ticks = [maximum, maximum / 2, 0];

  const points = data.map((d, i) => ({
    x: PAD.left + i * step,
    y: baseline - (d.count / maximum) * innerHeight,
  }));
  const linePath = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
  const areaPath = `${linePath} L ${points[points.length - 1].x} ${baseline} L ${points[0].x} ${baseline} Z`;

  return (
    <View
      style={{ height: CHART_HEIGHT }}
      onLayout={(e) => setWidth(e.nativeEvent.layout.width)}
      accessible
      accessibilityLabel="요일별 학습량 차트">
      {width > 0 && (
        <Svg width={width} height={CHART_HEIGHT}>
          <Defs>
            <LinearGradient id="chartGradient" x1="0" y1="0" x2="0" y2="1">
              <Stop offset="0%" stopColor={brand.gold} stopOpacity={0.15} />
              <Stop offset="100%" stopColor={brand.gold} stopOpacity={0} />
            </LinearGradient>
          </Defs>

          {/* 그리드 · 수치 라벨 */}
          {ticks.map((val) => {
            const y = baseline - (val / maximum) * innerHeight;
            return (
              <Line
                key={val}
                x1={PAD.left}
                y1={y}
                x2={PAD.left + innerWidth}
                y2={y}
                stroke="#F5F5F5"
                strokeWidth={1.5}
              />
            );
          })}
          {ticks.map((val) => (
            <SvgText
              key={val}
              x={PAD.left - 10}
              y={baseline - (val / maximum) * innerHeight + 4}
              textAnchor="end"
              fontSize={11}
              fill={brand.muted}>
              {val}
            </SvgText>
          ))}

          <Path d={areaPath} fill="url(#chartGradient)" />
          <Path
            d={linePath}
            fill="none"
            stroke={brand.gold}
            strokeWidth={2}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          {points.map((p, i) => (
            <Circle key={i} cx={p.x} cy={p.y} r={4} fill={brand.gold} stroke="#FFFFFF" strokeWidth={2.5} />
          ))}

          {/* X축 요일 */}
          {data.map((d, i) => (
            <SvgText
              key={d.day}
              x={points[i].x}
              y={CHART_HEIGHT - 8}
              textAnchor="middle"
              fontSize={11}
              fill={brand.ink}>
              {d.day}
            </SvgText>
          ))}
        </Svg>
      )}
    </View>
  );
}
