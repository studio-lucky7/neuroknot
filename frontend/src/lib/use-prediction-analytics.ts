import { useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { ApiError, useAuth } from './auth';
import { PREDICTION_DEMO, prediction, predictionError, type Analytics } from './prediction';

export function usePredictionAnalytics() {
  const { token, expireSession } = useAuth();
  const [report, setReport] = useState<Analytics | null>(null);
  const [error, setError] = useState('');
  const [retryCount, setRetryCount] = useState(0);

  useFocusEffect(useCallback(() => {
    if (!token || PREDICTION_DEMO) return;
    let active = true;
    setReport(null);
    setError('');
    void prediction(token).analytics().then((data) => {
      if (active) setReport(data);
    }).catch((reason) => {
      if (!active) return;
      if (reason instanceof ApiError && reason.status === 401) expireSession(token);
      else setError(predictionError(reason));
    });
    return () => { active = false; };
  }, [expireSession, retryCount, token]));

  return { report, error, retry: () => setRetryCount((count) => count + 1) };
}
