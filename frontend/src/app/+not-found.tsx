import { Redirect } from 'expo-router';

// Recover old Expo Go links through the session-aware entry point.
export default function NotFoundScreen() {
  return <Redirect href="/" />;
}
