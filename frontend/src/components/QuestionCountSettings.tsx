import { useFocusEffect } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import { Pressable, Text, View } from 'react-native';
import { ApiError, useAuth } from '@/lib/auth';
import { prediction, predictionError, type PredictionSettings, type QuestionCount } from '@/lib/prediction';
import { PrimaryButton } from './PrimaryButton';

export function QuestionCountSettings() {
  const { token, expireSession } = useAuth();
  const [settings, setSettings] = useState<PredictionSettings | null>(null);
  const count = settings?.questions_per_passage ?? null;
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const requestId = useRef(0);
  const pending = useRef(false);

  const showError = useCallback((reason: unknown) => {
    if (token && reason instanceof ApiError && reason.status === 401) expireSession(token);
    else setError(predictionError(reason));
  }, [expireSession, token]);

  useFocusEffect(useCallback(() => {
    if (!token) return;
    const id = ++requestId.current;
    setError('');
    void prediction(token).settings().then((data) => {
      if (id === requestId.current) setSettings(data);
    }).catch((reason) => {
      if (id === requestId.current) showError(reason);
    });
    return () => { requestId.current += 1; };
  }, [revision, showError, token]));

  async function save(next: QuestionCount) {
    if (!token || pending.current || next === count) return;
    pending.current = true;
    const id = ++requestId.current;
    setSaving(true);
    setError('');
    try {
      const data = await prediction(token).setQuestionCount(next, settings?.revision);
      if (id === requestId.current) setSettings(data);
    } catch (reason) {
      if (id === requestId.current) {
        if (reason instanceof ApiError && reason.status === 409) setSettings(null);
        showError(reason);
      }
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return (
    <View className="gap-4 rounded-[28px] border border-brand-border bg-white p-5">
      <Text className="text-base font-black text-brand-ink">지문당 문항 수</Text>
      <Text className="text-sm leading-5 text-brand-muted">다음 지문부터 적용돼요. 하루 학습 목표는 읽기 취향에서 바꿀 수 있어요.</Text>
      {count !== null ? (
        <View accessibilityRole="radiogroup" className="flex-row gap-2">
          {([1, 2, 3] as const).map((value) => (
            <Pressable
              key={value}
              accessibilityRole="radio"
              accessibilityState={{ checked: count === value, disabled: saving }}
              disabled={saving}
              className={`flex-1 items-center rounded-xl border px-2 py-3 ${count === value ? 'border-brand-gold bg-brand-cream' : 'border-brand-border'}`}
              onPress={() => { void save(value); }}>
              <Text className="font-bold text-brand-ink">{value}문항</Text>
            </Pressable>
          ))}
        </View>
      ) : !error && <Text className="text-sm text-brand-muted">설정을 불러오는 중이에요…</Text>}
      {!!error && (
        <>
          <Text accessibilityRole="alert" className="text-sm text-brand-danger">{error}</Text>
          <PrimaryButton label="설정 다시 불러오기" variant="outline" onPress={() => setRevision((value) => value + 1)} />
        </>
      )}
    </View>
  );
}
