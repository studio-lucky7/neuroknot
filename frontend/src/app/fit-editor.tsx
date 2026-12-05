import { Redirect } from 'expo-router';
import FitEditor from '@/components/FitEditor';

export default function FitEditorScreen() {
  return __DEV__ ? <FitEditor /> : <Redirect href="/" />;
}
