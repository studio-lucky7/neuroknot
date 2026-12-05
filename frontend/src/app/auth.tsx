import { useEffect, useRef, useState } from 'react';
import { Image } from 'expo-image';
import { ArrowLeft, Eye, EyeOff, Mail, LockKeyhole, KeyRound } from 'lucide-react-native';
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { ApiError, request, useAuth } from '@/lib/auth';
import { brand } from '@/constants/brand';
type Mode = 'login' | 'signup' | 'forgot' | 'reset';
const copy = {
 login: ['오늘도, 너트와 한 편', '읽는 만큼 단단해지는 나를 만나세요.', '로그인'],
 signup: ['첫 번째 페이지를 열어요', '이메일 하나로 나만의 읽기 여정을 시작해요.', '회원가입'],
 forgot: ['다시 만날 수 있도록', '가입한 이메일로 재설정 코드를 보내드려요.', '재설정 코드 보내기'],
 reset: ['새로운 비밀번호로 시작', '메일로 받은 코드를 입력하고 비밀번호를 바꿔요.', '비밀번호 변경'],
};
export default function AuthScreen() {
 const { authenticate }=useAuth(); const [mode,setMode]=useState<Mode>('login');
 const [email,setEmail]=useState(''); const [password,setPassword]=useState(''); const [confirm,setConfirm]=useState(''); const [code,setCode]=useState('');
 const [visible,setVisible]=useState(false); const [confirmVisible,setConfirmVisible]=useState(false); const [busy,setBusy]=useState(false); const pending=useRef(false);
 const [message,setMessage]=useState(''); const [success,setSuccess]=useState(false); const [duplicate,setDuplicate]=useState(false);
 const [remaining,setRemaining]=useState(0); const [cooldown,setCooldown]=useState(0);
 useEffect(()=>{const timer=setInterval(()=>{setRemaining(v=>Math.max(0,v-1));setCooldown(v=>Math.max(0,v-1));},1000);return()=>clearInterval(timer);},[]);
 function change(next:Mode) { if(pending.current)return; setMode(next);setPassword('');setConfirm('');setVisible(false);setConfirmVisible(false);setMessage('');setDuplicate(false);setSuccess(false);setCode(''); }
 function error(e:unknown) { setSuccess(false);setMessage(e instanceof ApiError?e.message:'연결이 원활하지 않아요. 잠시 후 다시 시도해 주세요.'); }
 async function sendCode() { const data=await request('/auth/forgot-password',{email:email.trim()}); setRemaining(data.expires_in??600);setCooldown(60);setMode('reset');setSuccess(true);setMessage(data.message); }
 async function submit() {
  if(pending.current)return;
  if((mode==='signup'||mode==='reset')&&password!==confirm){setSuccess(false);setMessage('비밀번호가 서로 달라요. 다시 확인해 주세요.');return;}
  pending.current=true;setBusy(true);setMessage('');setDuplicate(false);setSuccess(false);
  try {
   if(mode==='forgot') await sendCode();
   else if(mode==='reset') { await request('/auth/reset-password',{token:code.trim(),password});setMode('login');setPassword('');setConfirm('');setCode('');setSuccess(true);setMessage('비밀번호를 변경했어요. 새 비밀번호로 로그인해 주세요.'); }
   else await authenticate(email.trim(),password,mode==='signup');
  }catch(e){setDuplicate(mode==='signup'&&e instanceof ApiError&&e.status===409);error(e);}
  finally{pending.current=false;setBusy(false);}
 }
 async function resend(){if(pending.current||cooldown)return;pending.current=true;setBusy(true);try{await sendCode();}catch(e){error(e);}finally{pending.current=false;setBusy(false);}}
 const hasPassword=mode!=='forgot'; const needsConfirm=mode==='signup'||mode==='reset';
 const disabled=busy||(mode==='reset'? !code.trim()||!password||!confirm:!email.trim()||(hasPassword&&!password)||(needsConfirm&&!confirm));
 return <SafeAreaView style={s.page}><KeyboardAvoidingView style={{flex:1}} behavior={Platform.OS==='ios'?'padding':undefined}><ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.content}>
  <View style={s.brandRow}><Text style={s.wordmark}>neuroknot</Text><Text style={s.tag}>DAILY READING</Text></View>
  <View style={s.hero}><View style={s.halo}/><Image source={require('../../assets/wardrobe/nut-base.png')} contentFit="contain" style={s.mascot}/><View style={s.bubble}><Text style={s.bubbleText}>{mode==='login'?'오늘의 한 편, 같이 읽을까요?':'천천히, 한 페이지씩 함께해요.'}</Text></View></View>
  <View style={s.card}>
   {mode!=='login'&&<Pressable accessibilityRole="button" accessibilityLabel="로그인으로 돌아가기" disabled={busy} onPress={()=>change('login')} style={s.back}><ArrowLeft size={18} color={brand.muted}/><Text style={s.muted}>로그인</Text></Pressable>}
   <Text style={s.title}>{copy[mode][0]}</Text><Text style={s.subtitle}>{copy[mode][1]}</Text>
   {mode!=='reset'?<View style={s.fieldGroup}><Text style={s.label}>이메일</Text><View style={s.inputRow}><Mail size={18} color={brand.muted}/><TextInput accessibilityLabel="이메일" placeholder="hello@example.com" placeholderTextColor={brand.faint} value={email} onChangeText={v=>{setEmail(v);setDuplicate(false);setMessage('');}} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" textContentType="emailAddress" style={s.input} editable={!busy}/></View></View>:<View style={s.fieldGroup}><Text style={s.label}>재설정 코드</Text><Text style={s.muted}>{email} · 스팸함도 확인해 주세요.</Text><View style={s.inputRow}><KeyRound size={18} color={brand.muted}/><TextInput accessibilityLabel="재설정 코드" placeholder="메일에서 코드를 복사해 붙여넣기" placeholderTextColor={brand.faint} value={code} onChangeText={setCode} autoCapitalize="none" autoCorrect={false} style={s.input} editable={!busy}/></View><View style={s.between}><Text style={s.muted}>{remaining>0?'유효 시간 '+Math.floor(remaining/60)+':'+String(remaining%60).padStart(2,'0'):'코드가 만료됐다면 재발송해 주세요.'}</Text><Pressable accessibilityRole="button" disabled={busy||cooldown>0} onPress={resend}><Text style={[s.link,{opacity:busy||cooldown>0?0.45:1}]}>{cooldown>0?cooldown+'초 후 재발송':'코드 재발송'}</Text></Pressable></View></View>}
   {hasPassword&&<View style={s.fieldGroup}><Text style={s.label}>{mode==='reset'?'새 비밀번호':'비밀번호'}</Text><View style={s.inputRow}><LockKeyhole size={18} color={brand.muted}/><TextInput accessibilityLabel="비밀번호" placeholder="비밀번호를 입력해 주세요" placeholderTextColor={brand.faint} value={password} onChangeText={setPassword} secureTextEntry={!visible} textContentType={mode==='login'?'password':'newPassword'} autoCapitalize="none" autoCorrect={false} style={s.input} editable={!busy}/><Pressable accessibilityRole="button" accessibilityLabel={visible?'비밀번호 숨기기':'비밀번호 보기'} onPress={()=>setVisible(!visible)} hitSlop={12}>{visible?<EyeOff size={20} color={brand.muted}/>:<Eye size={20} color={brand.muted}/>}</Pressable></View></View>}
   {needsConfirm&&<View style={s.fieldGroup}><Text style={s.label}>비밀번호 확인</Text><View style={s.inputRow}><LockKeyhole size={18} color={brand.muted}/><TextInput accessibilityLabel="비밀번호 확인" placeholder="한 번 더 입력해 주세요" placeholderTextColor={brand.faint} value={confirm} onChangeText={setConfirm} secureTextEntry={!confirmVisible} autoCapitalize="none" autoCorrect={false} style={s.input} editable={!busy}/><Pressable accessibilityRole="button" accessibilityLabel={confirmVisible?'비밀번호 확인 숨기기':'비밀번호 확인 보기'} onPress={()=>setConfirmVisible(!confirmVisible)} hitSlop={12}>{confirmVisible?<EyeOff size={20} color={brand.muted}/>:<Eye size={20} color={brand.muted}/>}</Pressable></View><Text style={s.hint}>길이·문자 조합 제한 없이 설정할 수 있어요.</Text></View>}
   {!!message&&<View style={[s.notice,{backgroundColor:success?'#ECF8EF':'#FFF0E8'}]}><Text accessibilityRole="alert" style={{color:success?'#2B7044':'#9A4729',lineHeight:21}}>{message}</Text></View>}
   {duplicate?<View style={{gap:10}}><Text style={s.muted}>이미 만난 적 있는 이메일이에요. 어디로 갈까요?</Text><Pressable accessibilityRole="button" style={s.button} onPress={()=>change('forgot')}><Text style={s.buttonText}>비밀번호 찾기</Text></Pressable><Pressable accessibilityRole="button" style={s.outline} onPress={()=>change('login')}><Text style={s.link}>로그인하러가기</Text></Pressable></View>:<Pressable accessibilityRole="button" accessibilityState={{disabled}} disabled={disabled} onPress={submit} style={[s.button,disabled&&{opacity:0.45}]}>{busy?<ActivityIndicator color="#fff"/>:<Text style={s.buttonText}>{copy[mode][2]}</Text>}</Pressable>}
   {mode==='login'&&<View style={s.between}><Pressable accessibilityRole="button" disabled={busy} onPress={()=>change('forgot')}><Text style={s.muted}>비밀번호를 잊으셨나요?</Text></Pressable><Pressable accessibilityRole="button" disabled={busy} onPress={()=>change('signup')}><Text style={s.link}>회원가입</Text></Pressable></View>}
  </View><Text style={s.footer}>매일 한 편, 나를 위한 작은 성장</Text>
 </ScrollView></KeyboardAvoidingView></SafeAreaView>;
}
const s=StyleSheet.create({
 page:{flex:1,backgroundColor:'#FFF8ED'},content:{padding:24,paddingTop:16,paddingBottom:40,maxWidth:500,width:'100%',alignSelf:'center'},
 brandRow:{flexDirection:'row',justifyContent:'space-between',alignItems:'center'},wordmark:{fontSize:23,fontWeight:'900',color:brand.ink,letterSpacing:-1},tag:{fontSize:9,letterSpacing:2,color:brand.muted},
 hero:{height:220,alignItems:'center',justifyContent:'center',marginVertical:10},halo:{position:'absolute',width:180,height:180,borderRadius:90,backgroundColor:'#FFE9BB'},mascot:{width:190,height:200,marginTop:-10},
 bubble:{position:'absolute',bottom:0,backgroundColor:'#fff',paddingHorizontal:17,paddingVertical:10,borderRadius:20,borderWidth:1,borderColor:brand.border},bubbleText:{fontSize:12,color:brand.body,fontWeight:'600'},
 card:{backgroundColor:'#fff',borderRadius:28,padding:24,gap:18,borderWidth:1,borderColor:'#F1E5D4',boxShadow:'0 12px 35px rgba(106, 68, 28, 0.05)'},title:{fontSize:24,fontWeight:'800',letterSpacing:-0.9,color:brand.ink},subtitle:{fontSize:13,color:brand.muted,lineHeight:21,marginTop:-10},
 fieldGroup:{gap:8},label:{fontSize:13,fontWeight:'700',color:brand.body},inputRow:{minHeight:54,flexDirection:'row',alignItems:'center',gap:10,backgroundColor:'#FFFCF7',borderWidth:1,borderColor:'#EBE1D3',borderRadius:14,paddingHorizontal:14},input:{flex:1,minWidth:0,fontSize:14,color:brand.ink,paddingVertical:15},hint:{fontSize:11,color:brand.muted,lineHeight:17},
 button:{height:54,backgroundColor:'#DA8A23',alignItems:'center',justifyContent:'center',borderRadius:15},buttonText:{color:'#fff',fontSize:16,fontWeight:'800'},outline:{height:50,borderWidth:1,borderColor:brand.border,borderRadius:15,alignItems:'center',justifyContent:'center'},
 between:{flexDirection:'row',justifyContent:'space-between',alignItems:'center',gap:8,flexWrap:'wrap'},muted:{fontSize:12,color:brand.muted,lineHeight:19},link:{fontSize:13,color:'#A96114',fontWeight:'800'},notice:{padding:14,borderRadius:14},back:{flexDirection:'row',alignItems:'center',gap:5},footer:{textAlign:'center',fontSize:11,color:brand.muted,marginTop:24},
});
