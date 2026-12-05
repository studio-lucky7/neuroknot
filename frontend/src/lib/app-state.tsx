import { createContext, useContext, type ReactNode } from 'react';
import { request, useAuth } from './auth';
export type Profile = {
 categories: string[];
 level: string;
 goal: 'habit'|'understanding'|'knowledge'|'focus';
 daily_questions: 1|2|3;
 feedback: 'brief'|'detailed';
};
export const GOAL_LABELS = {habit:'매일 읽는 습관',understanding:'내용을 정확히 이해하기',knowledge:'새로운 지식 만나기',focus:'집중해서 읽기'};
type AppState = {
 ready: boolean; profile: Profile | null; studyDone: boolean; studiedDays: string[];
 completeOnboarding: (profile: Profile)=>Promise<void>;
 markStudyDone: ()=>Promise<void>;
};
const Context=createContext<AppState|null>(null);
function todayKey() {const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()); const get=(type:string)=>parts.find(p=>p.type===type)?.value;return get('year')+'-'+get('month')+'-'+get('day');}
export function readingStreak(days:string[]) {
 const recorded=new Set(days);const day=new Date(todayKey()+'T12:00:00Z');let count=0;
 if(!recorded.has(todayKey()))day.setUTCDate(day.getUTCDate()-1);
 while(recorded.has(day.toISOString().slice(0,10))){count++;day.setUTCDate(day.getUTCDate()-1);}
 return count;
}
export function AppStateProvider({children}:{children:ReactNode}) {
 const {user,token,update}=useAuth();
 return <Context.Provider value={{
 ready:true,profile:user?.profile??null,studyDone:user?.study_done_on===todayKey(),studiedDays:user?.study_days??[],
 completeOnboarding:async(profile)=>{update(await request('/profile',profile,token!));},
 markStudyDone:async()=>{update(await request('/profile/study-complete',{},token!));},
 // Learning history belongs to the account; logout does not erase preferences.
 }}>{children}</Context.Provider>;
}
export function useAppState(){const value=useContext(Context);if(!value)throw new Error('AppStateProvider required');return value;}
