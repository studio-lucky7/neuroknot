import { Text, View } from 'react-native';
import { brand } from '@/constants/brand';

export default function FitEditor() {
  return <View style={{ flex: 1, backgroundColor: brand.cream, padding: 24, justifyContent: 'center', gap: 16 }}>
    <Text style={{ fontSize: 24, fontWeight: '800', color: brand.ink }}>컴퓨터에서 맞춰보세요</Text>
    <Text style={{ color: brand.body, lineHeight: 24 }}>피팅 편집은 컴퓨터 브라우저에서 사용할 수 있어요. 같은 프로젝트의 앱 배치에 저장됩니다.</Text>
    <Text selectable style={{ color: brand.muted }}>http://localhost:8081/fit-editor</Text>
  </View>;
}
