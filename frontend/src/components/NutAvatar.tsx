import { Image } from 'expo-image';
import { View } from 'react-native';
import { wardrobeAssets } from '@/lib/wardrobe-assets';
import frameData from '@/lib/wardrobe-frames.json';
import type { WardrobeFrames } from '@/lib/fit-editor';
export function NutAvatar({ equipped = {}, size = 260, framesOverride = frameData, baseOpacity = 1 }: { equipped?: Record<string, string>; size?: number; framesOverride?: WardrobeFrames; baseOpacity?: number }) {
 return <View accessibilityLabel="착용한 너트 캐릭터" style={{width:size,height:size}}>
  <Image source={require('../../assets/wardrobe/nut-base.png')} style={{position:'absolute',width:size,height:size,opacity:baseOpacity}} contentFit="contain"/>
  {/* Back to front: a scarf always covers a top; hair always covers glasses. */}
  {['top','scarf','glasses','wig'].map((slot,index) => {
   const id=equipped[slot],f=framesOverride[id];if(!id||!wardrobeAssets[id]||!f)return null;
   return <Image key={slot} pointerEvents="none" source={wardrobeAssets[id]} contentFit="contain" style={{position:'absolute',zIndex:index+1,left:f.left*size,top:f.top*size,width:f.width*size,height:f.width*size}} />;
  })}
 </View>;
}
