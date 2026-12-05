import { useEffect, useState } from 'react';
import { Platform, Pressable, ScrollView, Text, View } from 'react-native';
import { Link } from 'expo-router';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Coins, ReceiptText, RotateCcw } from 'lucide-react-native';
import { PrimaryButton } from '@/components/PrimaryButton';
import { NutAvatar } from '@/components/NutAvatar';
import { ApiError, request, useAuth } from '@/lib/auth';
import { brand } from '@/constants/brand';
import { OutfitReceipt, type WardrobeItem as Item } from '@/components/OutfitReceipt';
const categories:Record<string,string> = {wig:'가발',glasses:'안경',scarf:'목도리',top:'상의'};
export default function Wardrobe() {
 const {user,token,update}=useAuth();const [items,setItems]=useState<Item[]>([]);const [busy,setBusy]=useState(false);
 const [receiptOpen,setReceiptOpen]=useState(false);
 const [message,setMessage]=useState('');const [category,setCategory]=useState('wig');const [preview,setPreview]=useState<Record<string,Item>>({});
 async function load(){try{const data=await request('/wardrobe',undefined,token!);setItems(data.items);update(data.user);setMessage('');}catch(e){setMessage(e instanceof ApiError?e.message:'옷장을 불러오지 못했어요.');}}
 useEffect(()=>{void load();},[token]);
 async function equip(item:Item){if(busy)return;setBusy(true);try{update(await request('/wardrobe/equip',{item_id:item.id},token!));setPreview(prev=>{const next={...prev};delete next[item.category];return next;});setMessage(item.name+' 착용 완료!');}catch(e){setMessage(e instanceof ApiError?e.message:'연결을 확인해 주세요.');}finally{setBusy(false);}}
 async function remove(){if(busy)return;setBusy(true);try{update(await request('/wardrobe/unequip',{category},token!));setPreview(prev=>{const next={...prev};delete next[category];return next;});setMessage(categories[category]+' 착용을 해제했어요.');}catch(e){setMessage(e instanceof ApiError?e.message:'연결을 확인해 주세요.');}finally{setBusy(false);}}

 const selected=Object.values(preview);
 const equipped={...user?.equipped,...Object.fromEntries(selected.map(item=>[item.category,item.id]))};
 async function checkout(){
  if(busy||!selected.length)return;setBusy(true);setMessage('');
  try{update(await request('/wardrobe/equip-set',{item_ids:selected.map(i=>i.id)},token!));setPreview({});setMessage('선택한 코디를 모두 입혔어요!');setReceiptOpen(false);}
  catch(e){setMessage(e instanceof ApiError?e.message:'연결을 확인해 주세요.');}finally{setBusy(false);}
 }

 return <SafeAreaView style={{flex:1,backgroundColor:brand.cream}}><ScrollView contentContainerStyle={{padding:22,gap:18,paddingBottom:40,maxWidth:650,width:'100%',alignSelf:'center'}}>
 <View style={{flexDirection:'row',justifyContent:'space-between',alignItems:'center',gap:8}}>
 <View style={{flex:1}}><Text style={{fontSize:23,fontWeight:'900',color:brand.ink}}>너트의 드레스룸</Text><Text style={{fontSize:11,color:brand.muted,marginTop:5}}>작은 취향을 모아, 나만의 너트로</Text></View>
 <View style={{flexDirection:'row',gap:8,alignItems:'center'}}>
 <Pressable accessibilityRole="button" accessibilityLabel="선택한 코디 계산표 열기" accessibilityState={{expanded:receiptOpen}} onPress={()=>{setMessage('');setReceiptOpen(true);}} style={{width:44,height:44,borderRadius:22,backgroundColor:'#fff',borderWidth:1,borderColor:brand.border,alignItems:'center',justifyContent:'center'}}>
 <ReceiptText size={21} color={brand.body}/>{selected.length>0&&<View style={{position:'absolute',right:-3,top:-4,width:18,height:18,borderRadius:9,backgroundColor:'#A66A1F',alignItems:'center',justifyContent:'center'}}><Text style={{fontSize:10,fontWeight:'800',color:'#fff'}}>{selected.length}</Text></View>}
 </Pressable>
 <View style={{flexDirection:'row',gap:5,alignItems:'center',backgroundColor:'#FFE9B3',padding:12,borderRadius:20}}><Coins size={18} color="#AD7019"/><Text style={{fontWeight:'800',color:brand.ink}}>{user?.coins??0}</Text></View>
 </View></View>
 <View style={{backgroundColor:'#FFEFD5',borderRadius:30,padding:12,alignItems:'center'}}><Text style={{fontSize:11,letterSpacing:2,color:brand.muted,marginTop:10}}>{selected.length?'FITTING ROOM':'MY LITTLE NUT'}</Text><NutAvatar equipped={equipped}/><Text style={{fontWeight:'700',color:brand.body,marginBottom:12}}>{selected.length?selected.length+'개 조합 미리보기':'오늘의 너트, 준비 완료!'}</Text>{selected.length>0&&<Pressable accessibilityRole="button" onPress={()=>setPreview({})} style={{flexDirection:'row',gap:6,padding:8}}><RotateCcw size={14} color={brand.muted}/><Text style={{fontSize:12,color:brand.muted}}>현재 착용으로 돌아가기</Text></Pressable>}</View>
 <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{gap:8}}>{Object.entries(categories).map(([id,name])=><Pressable key={id} accessibilityRole="button" accessibilityState={{selected:category===id}} onPress={()=>{setCategory(id);}} style={{paddingHorizontal:17,paddingVertical:12,borderRadius:20,backgroundColor:category===id?'#513521':'#fff'}}><Text style={{fontSize:13,fontWeight:'700',color:category===id?'#fff':brand.body}}>{name} {items.filter(i=>i.category===id).length}</Text></Pressable>)}</ScrollView>
 <View style={{flexDirection:'row',justifyContent:'space-between',alignItems:'center'}}><Text style={{fontWeight:'800',color:brand.body}}>{categories[category]} 컬렉션</Text><Pressable accessibilityRole="button" disabled={busy||!user?.equipped?.[category]} onPress={remove}><Text style={{fontSize:12,color:brand.muted}}>이 부위 벗기기</Text></Pressable></View>
 {!!message&&<Text accessibilityRole="alert" style={{color:brand.body}}>{message}</Text>}
 {!items.length&&<PrimaryButton label="다시 불러오기" onPress={()=>void load()}/>}
 <View style={{flexDirection:'row',flexWrap:'wrap',gap:12}}>{items.filter(i=>i.category===category).map(item=>{
 const owned=user?.owned.includes(item.id);const wearing=user?.equipped?.[category]===item.id;const affordable=(user?.coins??0)>=item.price;
 const rarity=item.price>=500?'스페셜':item.price>=200?'프리미엄':'베이직';
 return <View key={item.id} style={{width:'47%',flexGrow:1,backgroundColor:'#fff',borderWidth:1,borderColor:preview[item.category]?.id===item.id?'#D99A39':brand.border,borderRadius:22,padding:12,gap:10}}>
 <Pressable accessibilityRole="button" accessibilityLabel={item.name+' 미리 입어보기'} onPress={()=>setPreview(prev=>({...prev,[item.category]:item}))} style={{alignItems:'center',backgroundColor:'#FFFAF1',borderRadius:15}}><NutAvatar equipped={{[category]:item.id}} size={130}/></Pressable>
 <Text style={{fontSize:10,color:item.price>=500?'#8D62AC':'#AD7938',fontWeight:'800'}}>{rarity}</Text><Text style={{fontSize:14,fontWeight:'800',color:brand.ink}}>{item.name}</Text><Text style={{fontSize:12,color:brand.muted}}>{owned?'내 옷장에 있어요':item.price+'코인'}</Text>
 <Pressable accessibilityRole="button" disabled={busy||wearing||(!owned&&!affordable)} onPress={()=>void equip(item)} style={{paddingVertical:12,borderRadius:12,alignItems:'center',backgroundColor:wearing?'#EEE7DE':!owned&&!affordable?'#F4F1ED':'#E4A248'}}><Text style={{fontSize:12,fontWeight:'800',color:wearing||(!owned&&!affordable)?brand.muted:'#fff'}}>{wearing?'착용 중':owned?'입히기':affordable?'구매하고 입히기':'코인이 부족해요'}</Text></Pressable></View>;
 })}</View>

 <Text style={{fontSize:11,color:brand.muted,lineHeight:18}}>가발·안경·목도리·상의는 각각 하나씩 조합할 수 있어요. 미리 입어보기는 무료이며, 구매한 아이템은 다시 코인을 쓰지 않고 입을 수 있어요.</Text>
 {__DEV__&&Platform.OS==='web'&&<Link href="/fit-editor" style={{fontSize:12,color:'#9A642B',textDecorationLine:'underline'}}>피팅 편집 열기</Link>}
 </ScrollView>
 <OutfitReceipt visible={receiptOpen} selected={selected} owned={user?.owned??[]} coins={user?.coins??0} busy={busy} message={message} onClose={()=>setReceiptOpen(false)} onRemove={slot=>setPreview(prev=>{const next={...prev};delete next[slot];return next;})} onCheckout={()=>void checkout()}/>
 </SafeAreaView>;
}
