import { useEffect, useRef, useState } from 'react';
import { Animated, Easing, Modal, Platform, Pressable, ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useReducedMotion } from 'react-native-reanimated';
import { ReceiptText, X } from 'lucide-react-native';
import { PrimaryButton } from '@/components/PrimaryButton';
import { brand } from '@/constants/brand';

export type WardrobeItem = { id: string; name: string; price: number; category: string };
const categoryNames: Record<string, string> = { wig: '가발', glasses: '안경', scarf: '목도리', top: '상의' };
const removeColor = '#A34434';

export function OutfitReceipt({ visible, selected, owned, coins, busy, message, onClose, onRemove, onCheckout }: {
  visible: boolean;
  selected: WardrobeItem[];
  owned: string[];
  coins: number;
  busy: boolean;
  message: string;
  onClose: () => void;
  onRemove: (category: string) => void;
  onCheckout: () => void;
}) {
  const [presented, setPresented] = useState(visible);
  const progress = useRef(new Animated.Value(0)).current;
  const { height } = useWindowDimensions();
  const reduceMotion = useReducedMotion();
  useEffect(() => {
    if (visible) setPresented(true);
    const animation = Animated.timing(progress, {
      toValue: visible ? 1 : 0,
      duration: reduceMotion ? 0 : visible ? 260 : 180,
      easing: Easing.out(Easing.cubic),
      useNativeDriver: Platform.OS !== 'web',
    });
    animation.start(({ finished }) => { if (finished && !visible) setPresented(false); });
    return () => animation.stop();
  }, [visible, progress, reduceMotion]);
  const total = selected.reduce((sum, item) => sum + (owned.includes(item.id) ? 0 : item.price), 0);
  return (
    <Modal visible={presented} transparent animationType="none" onRequestClose={onClose}>
      <View style={{ flex: 1, justifyContent: 'flex-end' }}>
        <Animated.View style={[StyleSheet.absoluteFill, { backgroundColor: 'rgba(61,43,31,0.35)', opacity: progress }]}>
          <Pressable accessibilityRole="button" accessibilityLabel="계산표 닫기" onPress={onClose} style={StyleSheet.absoluteFill} />
        </Animated.View>
        <Animated.View style={{ width: '100%', maxWidth: 650, maxHeight: '85%', alignSelf: 'center', transform: [{ translateY: progress.interpolate({ inputRange: [0, 1], outputRange: [height, 0] }) }] }}>
        <SafeAreaView edges={['bottom']} accessibilityViewIsModal style={{ flexShrink: 1, backgroundColor: brand.cream, borderTopLeftRadius: 28, borderTopRightRadius: 28 }}>
          <View style={{ width: 36, height: 4, borderRadius: 2, backgroundColor: brand.border, alignSelf: 'center', marginTop: 10 }} />
          <View style={{ paddingHorizontal: 22, paddingTop: 8, flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <ReceiptText size={22} color={brand.body} />
            <Text accessibilityRole="header" style={{ flex: 1, fontSize: 20, fontWeight: '800', color: brand.ink }}>선택한 코디 계산표</Text>
            <Pressable accessibilityRole="button" accessibilityLabel="계산표 닫기" onPress={onClose} style={{ width: 44, height: 44, alignItems: 'center', justifyContent: 'center' }}><X size={22} color={brand.body} /></Pressable>
          </View>
          <ScrollView style={{ flexShrink: 1 }} contentContainerStyle={{ padding: 22, paddingTop: 12, gap: 16 }}>
            {selected.length === 0 ? <Text style={{ color: brand.muted, lineHeight: 23, paddingVertical: 18 }}>아직 선택한 코디가 없어요. 아이템 이미지를 눌러 미리 입어보세요.</Text> : selected.map(item => (
              <View key={item.category} style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                <View style={{ flex: 1, gap: 4 }}><Text style={{ fontSize: 11, color: brand.muted }}>{categoryNames[item.category]}</Text><Text style={{ fontSize: 14, fontWeight: '700', color: brand.body }}>{item.name}</Text></View>
                <Text style={{ fontSize: 12, color: brand.body }}>{owned.includes(item.id) ? '보유 · 0코인' : item.price + '코인'}</Text>
                <Pressable accessibilityRole="button" accessibilityLabel={item.name + ' 미리보기 빼기'} disabled={busy} onPress={() => onRemove(item.category)} style={{ minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' }}><Text style={{ color: removeColor, fontSize: 13, fontWeight: '800', textDecorationLine: 'underline' }}>빼기</Text></Pressable>
              </View>
            ))}
            <View style={{ borderTopWidth: 1, borderStyle: 'dashed', borderColor: brand.border, paddingTop: 18, gap: 10 }}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}><Text style={{ fontSize: 16, fontWeight: '800', color: brand.ink }}>합계</Text><Text style={{ fontSize: 20, fontWeight: '900', color: brand.ink }}>{total}코인</Text></View>
              <Text style={{ fontSize: 12, color: total > coins ? removeColor : brand.muted }}>보유 {coins}코인 · {total <= coins ? '착용 후 ' + (coins - total) + '코인' : '부족한 코인 ' + (total - coins) + '코인'}</Text>
            </View>
            {!!message && <Text accessibilityRole="alert" style={{ color: brand.body, fontSize: 13 }}>{message}</Text>}
            {selected.length ? <PrimaryButton label={busy ? '코디 적용 중…' : total > 0 ? '구매하고 입히기' : '선택한 코디 입히기'} disabled={busy || total > coins} onPress={onCheckout} /> : <PrimaryButton label="아이템 고르기" onPress={onClose} />}
          </ScrollView>
        </SafeAreaView>
        </Animated.View>
      </View>
    </Modal>
  );
}
