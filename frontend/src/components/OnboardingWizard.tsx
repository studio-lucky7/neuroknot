import { useState } from 'react';
import { useRouter } from 'expo-router';
import { Pressable, ScrollView, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { ArrowLeft, Check } from 'lucide-react-native';
import { NutAvatar } from '@/components/NutAvatar';
import { PrimaryButton } from '@/components/PrimaryButton';
import { CATEGORIES, MAX_CATEGORIES } from '@/constants/categories';
import { ENGINE_LEVELS } from '@/constants/levels';
import { brand } from '@/constants/brand';
import { GOAL_LABELS, useAppState, type Profile } from '@/lib/app-state';
export function OnboardingWizard({editing=false}:{editing?:boolean}) {
 const {profile,completeOnboarding}=useAppState();const router=useRouter();
 const [started,setStarted]=useState(editing);const [step,setStep]=useState(0);
 const [categories,setCategories]=useState<string[]>(profile?.categories??[]);
 const [level,setLevel]=useState(profile?.level??'');
 const [goal,setGoal]=useState<Profile['goal']|null>(profile?.goal??null);
 const [questionCount,setQuestionCount]=useState<Profile['daily_questions']|null>(profile?.daily_questions??null);
 const [feedback,setFeedback]=useState<Profile['feedback']|null>(profile?.feedback??null);
 const [busy,setBusy]=useState(false);const [error,setError]=useState('');
 const questions=[
  ['어떤 이야기가 궁금하세요?','관심 있는 분야를 최대 3개 골라주세요.','선택한 분야의 지문을 오늘의 읽기에 우선 보여드려요.'],
  ['평소 글 읽기는 어떤가요?','지금의 느낌에 가장 가까운 답을 골라주세요.','성적을 매기는 질문이 아니에요. 내 프로필의 시작점으로 저장해요.'],
  ['읽기로 무엇을 얻고 싶나요?','가장 중요한 목표 하나를 골라주세요.','홈에서 내 목표를 기억하며 학습을 시작할 수 있어요.'],
  ['하루에 몇 문제 풀어볼까요?','부담 없이 꾸준히 풀 수 있는 문제 수를 골라주세요.','하루 목표를 정하는 설정이에요. 지문당 풀이 문항 수는 학습 설정에서 따로 바꿀 수 있어요.'],
  ['해설은 어떻게 보고 싶나요?','편하게 읽을 수 있는 방식을 골라주세요.','자세한 설명을 고르면 다른 오답의 해설도 처음부터 펼쳐 보여드려요.'],
 ];
 const options=step===0?CATEGORIES.map(c=>({id:c.id,label:c.label,desc:''})):step===1?ENGINE_LEVELS.map(c=>({id:c.id,label:({warming_up:"천천히 읽는 편이에요",cruising:"전체 흐름은 따라가요",high_speed:"글의 구조까지 파악해요",autonomous:"다른 지식과 연결하며 읽어요"})[c.id],desc:c.desc})):step===2?Object.entries(GOAL_LABELS).map(([id,label])=>({id,label,desc:''})):step===3?[1,2,3].map(v=>({id:String(v),label:v+'문제',desc:v===1?'하루 한 문제로 가볍게':v===2?'두 문제씩 차근차근':'세 문제로 탄탄하게'})):[{id:'brief',label:'핵심부터 간단히',desc:'정답과 내가 고른 오답을 먼저 봐요.'},{id:'detailed',label:'선택지별로 자세히',desc:'다른 오답의 이유까지 함께 펼쳐 봐요.'}];
 function selected(id:string){return step===0?categories.includes(id):step===1?level===id:step===2?goal===id:step===3?String(questionCount)===id:feedback===id;}
 function choose(id:string){setError('');if(step===0){setCategories(c=>c.includes(id)?c.filter(x=>x!==id):c.length<MAX_CATEGORIES?[...c,id]:c);}else if(step===1)setLevel(id);else if(step===2)setGoal(id as Profile['goal']);else if(step===3)setQuestionCount(Number(id) as Profile['daily_questions']);else setFeedback(id as Profile['feedback']);}
 const valid=step===0?categories.length>0:step===1?!!level:step===2?!!goal:step===3?!!questionCount:!!feedback;
 async function next(){if(step<4){setStep(step+1);return;}if(!goal||!questionCount||!feedback)return;setBusy(true);try{await completeOnboarding({categories,level,goal,daily_questions:questionCount,feedback});if(editing)router.replace('/');}catch{setError('저장하지 못했어요. 연결을 확인하고 다시 눌러 주세요.');}finally{setBusy(false);}}
 return <SafeAreaView style={{flex:1,backgroundColor:brand.cream}}><ScrollView contentContainerStyle={{padding:24,paddingBottom:40,gap:20,maxWidth:520,width:'100%',alignSelf:'center'}}>
 {!started?<><Text style={{fontSize:12,letterSpacing:2,color:brand.muted}}>WELCOME TO NEUROKNOT</Text><View style={{alignItems:'center'}}><NutAvatar size={230}/></View><Text style={{fontSize:30,fontWeight:'900',color:brand.ink,lineHeight:41}}>나에게 맞는 읽기,{"\n"}여기서 시작해요.</Text><Text style={{fontSize:16,lineHeight:27,color:brand.body}}>처음 한 번, 다섯 가지 질문으로 취향과 목표를 알려주세요. 약 1분이면 충분해요.</Text><Text style={{color:brand.muted,lineHeight:22}}>답변은 계정에 저장돼요. 다음 로그인에는 다시 묻지 않으며, 프로필에서 언제든 바꿀 수 있어요.</Text><PrimaryButton label="나의 읽기 설정하기" onPress={()=>setStarted(true)}/></>:<>
 <View style={{flexDirection:'row',justifyContent:'space-between',alignItems:'center'}}><Pressable accessibilityRole="button" accessibilityLabel="이전 질문" disabled={busy} onPress={()=>step?setStep(step-1):editing?router.back():setStarted(false)}><ArrowLeft color={brand.ink} size={22}/></Pressable><Text style={{color:brand.muted,fontWeight:'700'}}>나의 읽기 취향 · {step+1}/5</Text></View>
 <View style={{flexDirection:'row',gap:6}}>{[0,1,2,3,4].map(i=><View key={i} style={{flex:1,height:5,borderRadius:5,backgroundColor:i<=step?'#D99333':'#EADFCF'}}/>)}</View>
 <Text style={{fontSize:27,fontWeight:'900',color:brand.ink,lineHeight:38}}>{questions[step][0]}</Text><Text style={{color:brand.body,lineHeight:23}}>{questions[step][1]}</Text>
 {step===0 ? <View style={{gap:10}}>
 <View style={{flexDirection:'row',flexWrap:'wrap',gap:8}}>
 {options.map(option=><Pressable key={option.id} accessibilityRole="checkbox" accessibilityLabel={option.label} accessibilityState={{checked:selected(option.id)}} disabled={busy} onPress={()=>choose(option.id)} style={{width:'31%',flexGrow:1,minHeight:68,backgroundColor:selected(option.id)?'#FFF0D3':'white',paddingHorizontal:4,paddingVertical:12,borderRadius:16,borderWidth:1.5,borderColor:selected(option.id)?'#D99333':brand.border,alignItems:'center',justifyContent:'center',gap:6}}>
 {selected(option.id)?<Check size={14} color="#A66A1F"/>:<View style={{width:14,height:14,borderRadius:7,borderWidth:1,borderColor:brand.line}}/>}
 <Text style={{fontSize:12,fontWeight:'700',textAlign:'center',color:selected(option.id)?brand.ink:brand.body}}>{option.label}</Text>
 </Pressable>)}
 </View>
 <Text style={{fontSize:12,color:brand.muted,textAlign:'right'}}>{categories.length} / {MAX_CATEGORIES}개 선택</Text>
 </View> : options.map(option=><Pressable key={option.id} accessibilityRole="radio" accessibilityState={{checked:selected(option.id)}} disabled={busy} onPress={()=>choose(option.id)} style={{backgroundColor:selected(option.id)?'#FFF0D3':'white',padding:18,borderRadius:20,borderWidth:2,borderColor:selected(option.id)?'#D99333':brand.border,flexDirection:'row',alignItems:'center',gap:12}}><View style={{flex:1,gap:7}}><Text style={{fontSize:16,fontWeight:'800',color:brand.ink}}>{option.label}</Text>{!!option.desc&&<Text style={{fontSize:13,lineHeight:21,color:brand.muted}}>{option.desc}</Text>}</View>{selected(option.id)&&<Check size={19} color="#A66A1F"/>}</Pressable>)}
 <View style={{padding:16,borderRadius:16,backgroundColor:'#F3EADC'}}><Text style={{fontSize:12,lineHeight:21,color:brand.body}}>{questions[step][2]}</Text></View>
 {!!error&&<Text accessibilityRole="alert" style={{color:brand.danger}}>{error}</Text>}
 <PrimaryButton label={busy?'계정에 저장 중…':step===4?editing?'변경 내용 저장':'나의 읽기 시작하기':'다음'} disabled={!valid||busy} onPress={()=>void next()}/>
 </>}
 </ScrollView></SafeAreaView>;
}
