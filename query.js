"use strict";
const examples=[
 "한국은행의 1980~2025년 연도별 원·달러 평균 환율",
 "2000년 이후 한국과 미국의 물가상승률 비교",
 "최근 20년간 미국 장단기 국채금리 추이",
 "중국과 대만의 월별 생산자물가 비교"
];
const fail=msg=>{throw Error(msg)};
const clean=s=>s.replace(/[\s·ㆍ/]/g,"").toUpperCase();
const pad=n=>String(n).padStart(2,"0");
function identify(q,data){
 const text=clean(q);
 const tagged=[...q.matchAll(/\[([^\]]+)\]/g)].map(m=>m[1]);
 if(tagged.length) return tagged;
 if(Object.hasOwn(data,q)) return [q];
 const org=text.match(/^(IMF|OECD|BIS|BOJ|일본은행)/)?.[0];
 if(org){
  const source=org==="일본은행"?"BOJ":org;
  const match=Object.keys(data).filter(k=>k.startsWith(source+"/")&&text.includes(clean(data[k].label)));
  if(match.length===1)return match;
  fail("기관과 지표를 확인하고 아래 목록에서 계열을 선택하세요.");
 }
 const exact=Object.keys(data).filter(k=>clean(data[k].label)===text);
 if(exact.length===1)return exact;
 if(/원달러|달러원|USDKRW|KRWUSD/.test(text)){
  if(/종가/.test(text))return ["원/달러 환율(종가)"];
  if(/FRED|뉴욕/.test(text))return ["DEXKOUS"];
  if(/평균/.test(text)&&!/월별|월평균|분기/.test(text))return ["FX_AVG"];
  return ["731Y001/0000001"];
 }
 if(/미국|미국채|美/.test(text)&&/국채|장단기/.test(text)){
  const keys=[...text.replace(/최근\d+(년간?|개월)/,"").matchAll(/(?<!\d)(\d{1,2})(년|개월)/g)]
   .map(([,n,u])=>u==="개월"?n+"MONTH":n==="2"||n==="10"?"DGS"+n:n+"YEAR");
  if(!keys.length&&!/장단기|금리차|스프레드/.test(text))fail("미국 국채 만기를 지정하세요. 예: 10년물");
  return keys.length?keys:["DGS10","DGS2"];
 }
 if(/한국은행기준금리|한국기준금리/.test(text))return ["722Y001/0101000"];
 if(/물가|CPI|PPI|인플레이션/.test(text)){
  const both=/생산자|PPI/.test(text)&&/소비자|CPI/.test(text);
  if(both)fail("소비자물가와 생산자물가를 각각 조회하거나 목록에서 계열을 선택하세요.");
  const ppi=/생산자|PPI/.test(text);
  if(/중국|대만/.test(text)&&!/미국|한국/.test(text))
   return ["중국","대만"].filter(c=>text.includes(c)).map(c=>(c==="중국"?"CN":"TW")+(ppi?"_PPI":"_CPI"));
  if(!ppi&&!/중국|대만/.test(text)&&/한국|미국|한미/.test(text)){
   if(/월별|월간|지수/.test(text))fail("연간 물가상승률은 국가명과 물가상승률로, 월별 지수는 목록에서 선택하세요.");
   return ["한국","미국"].filter(c=>text.includes(c)||text.includes("한미")).map(c=>(c==="한국"?"KOR":"USA")+".FP.CPI.TOTL.ZG");
  }
 }
 if(/대만.*(가권|주가)|TAIEX/.test(text))return ["TAIEX"];
 const hits=Object.keys(data).filter(k=>text.includes(clean(data[k].label))&&clean(data[k].label).length>2);
 if(hits.length===1)return hits;
 fail("지표를 특정할 수 없습니다. 아래 목록에서 지표를 선택해 주세요.");
}
function periodRange(q,end){
 const years=[...q.matchAll(/(?:19|20)\d{2}(?!\d)/g)].map(m=>m[0]);
 const recent=q.match(/최근\s*(\d+)\s*(년|개월)/);
 if(recent){
  if(years.length||+recent[1]<1)fail("최근 기간 또는 시작·종료 연도를 하나만 지정하세요.");
  const n=+recent[1]*(recent[2]==="년"?12:1);
  if(end.length===4){
   if(n%12)fail("연간 계열은 연 단위로 조회하세요.");
   return [String(+end+1-n/12),end];
  }
  const months=+end.slice(0,4)*12+(end.includes("Q")?+end[5]*3:+end.slice(5,7))-n;
  if(end.length===10){
   const year=Math.floor((months-1)/12), month=months-year*12;
   const d=Math.min(+end.slice(8),new Date(Date.UTC(year,month,0)).getUTCDate());
   return [new Date(Date.UTC(year,month-1,d+1)).toISOString().slice(0,10),end];
  }
  if(end.includes("Q")&&n%3)fail("분기 계열은 3개월 단위로 조회하세요.");
  return [Math.floor(months/12)+(end.includes("Q")?"Q"+(Math.floor(months%12/3)+1):"-"+pad(months%12+1)),end];
 }
 if(years.length>2||years[0]>years[1])fail("조회 연도 순서를 확인하세요.");
 if(/최근|작년|지난해|올해|전년대비|전월대비/.test(clean(q)))fail("연도 범위 또는 최근 N년·N개월을 지정하세요.");
 if(/(?:19|20)\d{2}\s*(?:년\s*\d+\s*(월|분기)|[-.]\d{1,2}(?!\d))/.test(q))
  fail("기간은 연도 범위 또는 최근 N개월로 입력해 주세요.");
 if(years.length===1&&/까지|이전/.test(q))return ["",years[0]+"~"];
 return [years[0]||"",years[1]?years[1]+"~":years.length&&!/이후|부터|[~～]/.test(q)?years[0]+"~":"~"];
}
function aggregate(s,mode,asof){
 const groups={};
 for(const [p,v] of Object.entries(s.points)){
  const k=p.slice(0,4)+(mode==="월간"?p.slice(4,7):mode==="분기"?"Q"+Math.ceil(+p.slice(5,7)/3):"");
  (groups[k]??=[]).push(v);
 }
 const points={};
 for(const [p,vs] of Object.entries(groups)){
  const m=mode==="월간"?+p.slice(5):mode==="분기"?+p[5]*3:12;
  if(new Date(Date.UTC(+p.slice(0,4),m,1)).toISOString().slice(0,10)<=asof)
   points[p]=vs.reduce((a,b)=>a+b,0)/vs.length;
 }
 return {...s,points,mode};
}
function query(db,q){
 const keys=[...new Set(identify(q.trim(),db.data))];
 if(!keys.length||keys.length>4||keys.some(k=>!Object.hasOwn(db.data,k)))fail("목록에서 1~4개 지표를 선택하세요.");
 let text=q.replace(/\[[^\]]+\]/g,"");
 for(const key of keys)if(/^(IMF|OECD|BIS|BOJ)\//.test(key))
  text=clean(text).replace(clean(db.data[key].label),"").replace(clean(key),"");
 const target=/분기/.test(text)?"분기":/월별|월평균|월간/.test(text)?"월간":/연도별|연평균|연간|연별/.test(text)?"연간":null;
 if(keys.length===1&&keys[0]==="731Y001/0000001"&&target==="연간"&&/평균/.test(text))keys[0]="FX_AVG";
 let lines=keys.map(k=>({...db.data[k],key:k}));
 if(new Set(lines.map(s=>s.unit)).size>1||new Set(lines.map(s=>s.mode)).size>1)
  fail("같은 단위와 주기의 지표끼리 비교하세요.");
 let mode=lines[0].mode;
 const notes=[];
 if(/합계|누적|중앙값|최댓값|최솟값|기말|연말|월말/.test(text))fail("이 집계 방식은 아직 지원하지 않습니다.");
 if(keys.includes("FX_AVG")){
  notes.push("한국은행 731Y004 매매기준율의 공식 연평균을 사용합니다.");
 }else if(target&&target!==mode){
  if(mode!=="일간"||!keys.every(k=>/^(DGS2|DGS10|DEXKOUS|731Y001\/0000001|722Y001\/0101000)$/.test(k)||["UST","ECB"].includes(db.data[k].org)))
   fail("해당 주기로 변환할 수 없습니다. 원래 주기로 조회하세요.");
  lines=lines.map(s=>aggregate(s,target,db.asof));
  mode=target;
  notes.push("종료된 달력 기간의 관측일 단순평균입니다. 휴장일과 결측일은 제외하며 첫 기간은 일부만 포함될 수 있습니다.");
 }else if(/평균/.test(text))fail("월평균·분기평균·연평균 중 하나를 지정하세요.");
 if(target&&target!==mode)fail("요청 주기와 계열이 다릅니다.");
 if(keys.some(k=>k.endsWith(".FP.CPI.TOTL.ZG")))notes.push("세계은행 연간 소비자물가 상승률. 국가별 마지막 공표 연도가 다를 수 있습니다.");
 if(keys.some(k=>/^(CN|TW)_/.test(k)))notes.push("전년 동월 대비 증감률입니다. 대만 생산자물가는 2022년 1월부터 제공합니다.");
 const spread=keys.includes("DGS10")&&keys.includes("DGS2")&&lines.length===2;
 if(/금리차|스프레드/.test(text)&&!spread)fail("금리차는 미국 10년물과 2년물 비교에서 제공합니다.");
 if(spread)notes.push("금리차는 10년물에서 2년물을 뺀 값입니다. 두 금리가 모두 있는 기간에만 계산합니다.");
 const all=[...new Set(lines.flatMap(s=>Object.keys(s.points)))].sort();
 if(!all.length)fail("관측값이 없습니다.");
 let [lo,hi]=periodRange(text,all.at(-1));
 if(!lo&&hi==="~"&&lines.length>1){
  lo=lines.map(s=>Object.keys(s.points).sort()[0]).sort().at(-1);
  notes.push("공통 관측이 시작되는 기간부터 표시합니다.");
 }
 const dates=all.filter(p=>p>=lo&&p<=hi);
 if(keys.includes("FX_AVG")&&dates.includes("1964"))notes.push("1964년은 5월부터 관측된 부분 연도입니다.");
 if(!dates.length||lines.some(s=>!dates.some(p=>s.points[p]!=null)))fail("선택한 기간에 관측값이 없는 계열이 있습니다.");
 if(lo&&lo.slice(0,4)<dates[0].slice(0,4)||hi!=="~"&&hi.slice(0,4)>dates.at(-1).slice(0,4))notes.push("요청 기간 중 자료가 있는 범위만 표시합니다.");
 const rows=dates.map(d=>{
  const values=lines.map(s=>s.points[d]??null);
  if(spread)values.push(values.includes(null)?null:+(lines[keys.indexOf("DGS10")].points[d]-lines[keys.indexOf("DGS2")].points[d]).toFixed(6));
  return [d,...values];
 });
 const labels=["기간",...lines.map(s=>s.label+" ("+s.unit+")")];
 if(spread)labels.push("10년−2년 (%p)");
 return {q,mode,lines,notes,labels,rows};
}
function csv(result){
 return "\uFEFF"+[result.labels,...result.rows].map(row=>row.map(v=>'"'+String(v??"").replaceAll('"','""')+'"').join(",")).join("\r\n");
}
