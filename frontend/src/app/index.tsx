import { Redirect } from 'expo-router';
import { useAuth } from '@/lib/auth';
import { useAppState } from '@/lib/app-state';

// Expo Go opens `/`. Keep this entry available before authentication, too.
export default function EntryScreen() {
  const { user } = useAuth();
  const { ready, profile } = useAppState();
  if (!ready) return null;
  if (!user) return <Redirect href="/auth" />;
  if (!profile) return <Redirect href="/(onboarding)/categories" />;
  return <Redirect href="/(tabs)/study" />;
}
