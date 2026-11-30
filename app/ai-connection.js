import {createPresentationAiConnection} from '../vendor/foundation/presentation-ai-connection.js';
export function createAppAiConnection(onChange){
 let storage;try{storage=localStorage;}catch{}
 const query=new URLSearchParams(location.search),initial={};for(const key of ['provider','tool','model','profile','region','compartment','apiFormat'])if(query.has('ai-'+key))initial[key]=query.get('ai-'+key);
 return createPresentationAiConnection(document,{storage,initial,onChange,loadModels:async tool=>{
  let response,value;
  try{response=await fetch('/api/ai/models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tool})});value=await response.json();}
  catch{throw Error('모델 목록 서버에 연결하지 못했습니다. Python 실행 상태를 확인하거나 모델명을 직접 입력해 주세요.');}
  if(!response.ok)throw Error(value.error||'모델 목록을 조회하지 못했습니다. 직접 입력할 수 있습니다.');return value;
 },loadCapabilities:async()=>{const response=await fetch('/api/ai/capabilities',{cache:'no-store'});if(!response.ok)throw Error('AI 연결 서버가 없습니다. AI 편집 시작 파일을 실행해 주세요.');return response.json();}});
}
