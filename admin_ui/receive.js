"use strict";
const $ = id => document.getElementById(id);
const dialog = document.querySelector("dialog");
const names = ["综合驾驶舱","停车场实时数据","接收历史","异常检查","错误请求日志"];
const paths = ["M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
"M2 12h5l3-8 4 16 3-8h5","M3 11a9 9 0 1 1 2 7 M3 4v7h6 M12 7v6l4 2",
"M12 3L2 21h20z M12 9v5 M12 16v2"];
paths.push("M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4");
names.push("停车场管理");
paths.push("M3 3h18v18H3z M9 17V7h4a3 3 0 0 1 0 6H9");
names.push("屏幕管理");
paths.push("M2 4h20v13H2z M12 17v4 M7 21h10");
names.push("运行监控");
paths.push("M2 4h20v16H2z M3 12h4l3-5 4 10 3-5h5");
let view=0,page=1,filters={},setup,seq=0,rows=[];
const nav=document.querySelector("nav");
nav.innerHTML=names.map((n,i)=>`<button data-view="${i}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="${paths[i]}"/></svg>${n}</button>`).join("");
const esc = v => String(v).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
const time = v => v ? new Date(Date.parse(v)+28800000).toISOString().slice(0,19).replace("T"," ") : "—";
const tag = (text,kind="") => `<span class="tag ${kind}">${text}</span>`;
const table = (heads,body) => `<table><thead><tr>${heads.split("|").map(h=>`<th>${h}</th>`).join("")}</tr></thead><tbody>${body||'<tr><td colspan="10">暂无符合条件的事件</td></tr>'}</tbody></table>`;
const tr = (...cells)=>"<tr>"+cells.map(c=>"<td>"+c+"</td>").join("")+"</tr>";
const card = (label,value,note)=>`<article><small>${label}</small><strong>${value}</strong><small>${note}</small></article>`;
const status = b=>b?({OPEN:tag("开放"),CLOSED:tag("关闭","gray"),UNKNOWN:tag("无法确认","warn")})[b.status]:tag("待初始化","gray");
const outcome = r=>r.outcome==="STALE"?tag("迟到未覆盖","warn"):tag("已更新");
function age(now,then){
  if(!then)return "—";
  let n=Math.floor((Date.parse(now)-Date.parse(then))/1000);
  return n<0?"时间待核对":n<60?n+" 秒前":n<3600?Math.floor(n/60)+" 分钟前":Math.floor(n/3600)+" 小时 "+Math.floor(n%3600/60)+" 分前";
}
function change(b,p){
  if(!b||!p)return "无对照";
  if(b.freeCount==null||p.freeCount==null)return "不可比较";
  const n=b.freeCount-p.freeCount;
  return n>0?"+"+n:n||"未变化";
}
function overCapacity(status,n,cap){
  return status==="OPEN"&&Number.isInteger(n)&&Number.isInteger(cap)&&n>cap;
}
function capacityReading(l,b,showTotal=true){
  const n=b?.freeCount,cap=l.capacity;
  const over=overCapacity(b?.status,n,cap);
  const reading='<span class="num">'+esc(String(n??"—"))+'</span>'+((showTotal||over)?" / "+esc(String(cap??"—")):"");
  return over?'<strong data-over-limit style="color:#b42318">'+reading+'<br>余位超限 '+(n-cap)+' 个</strong>':reading;
}
function history(d){
  rows=d.rows;
  const body=rows.map((r,i)=>{
    const b=JSON.parse(r.body);
    return tr(time(r.received),esc(r.lot+" "+(d.lots[r.lot]||"")),esc(r.id),b.freeCount??"—",status(b),
      time(r.observed),outcome(r),`<button class="link" data-row="${i}">查看 JSON</button>`);
  }).join("");
  const max=Math.max(1,Math.ceil(d.total/10));
  return '<section><div class="line pad"><h2>'+(d.archive?'历史实测 · 不计入正式余位':'正式入库事件')+'</h2><small>按首次接收时间倒序 · 不含重复请求</small></div>'+
    (d.archive?"":'<div class="pad muted">最早可查 '+time(d.earliest)+' · '+(d.limited?'最近 30 天，最多 100000 条':'尚未开启轮转')+(d.truncated?' · 更早明细已截断，超出范围无法查询':'')+'</div>')+
    table("服务器接收时间|停车场|事件编号|余位|状态|平台采集时间|处理结果|详情",body)+
    `<footer><small>共 ${d.total} 条 · 每页 10 条</small><div class="tools"><button data-step="-1" ${page===1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
}
function renderErrors(d){
  rows=d.rows;
  $("stamp").className="";
  $("stamp").textContent="刷新于 "+time(d.now).slice(11);
  $("top").innerHTML=`<section class="pad">错误请求 · 已保留 ${d.retained} / 100 条。含既往实测请求，按接收时间倒序。</section>`;
  const body=rows.map((r,i)=>tr(time(r.received),esc(r.lot||"—"),tag(r.status,"warn"),
    esc(r.code),esc(r.reason),`<button class="link" data-row="${i}">查看详情</button>`)).join("");
  const max=Math.max(1,Math.ceil(d.total/10));
  $("content").innerHTML='<section>'+table("接收时间|停车场编号|HTTP|错误码|原因|脱敏数据",body)+
    `<footer><small>筛选结果 ${d.total} 条 · 每页 10 条</small><div class="tools"><button data-step="-1" ${page===1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
}
function render(d){
  if(view===7)return renderMonitor(d);
  if(view===6)return renderScreens(d);
  if(view===5)return renderLots(d);
  if(view===4)return renderErrors(d);
  if(view===2||view===3)Object.assign(d.lots,d.removed||{});
  const selected=$("lot").value;
  $("lot").options.length=1;
  for(const [id,n] of Object.entries(d.lots))$("lot").add(new Option(id+" "+n,id));
  $("lot").value=selected;
  const delayed=d.snapshot && Date.parse(d.now)-Date.parse(d.snapshot)>90000;
  $("stamp").textContent=d.snapshot?(delayed?"快照延迟，请核对采集服务 · ":"")+"快照 "+time(d.snapshot):"刷新于 "+time(d.now).slice(11);
  $("stamp").className=delayed?"tag warn":"";
  if(view<2)return ParkingBoard.draw(d,view,seq,delayed);
  $("top").innerHTML=view===3?`<section class="line pad"><span>下方为迟到或乱序事件（STALE）。格式错误、未授权等请求请查错误日志。</span><button data-view="4">错误请求日志</button></section>`:"";
  $("content").innerHTML=history(d);
}
async function refresh(){
  const ticket=++seq;
  try{
    const r=await fetch((view===7?"/demo/runtime?":view===6?"/demo/screens?":view===5?"/demo/lots?":view===4?"/demo/errors?":"/demo/data?")+new URLSearchParams({...filters,page,...(view<2?{details:false}:{})}),{signal:AbortSignal.timeout(8000)});
    if(ticket!==seq)return;
    if(r.status===401)return showLogin(false);
    if(!r.ok)throw Error(r.status===400?"请检查起止时间，截止时间须晚于起始时间。":"");
    const d=await r.json();
    if(ticket!==seq)return;
    render(d);
    $("error").textContent="";
  }catch(e){
    if(ticket===seq&&view===7)monitorUnavailable();
    if(ticket===seq)$("error").textContent=e.message.startsWith("请检查")?e.message:"刷新失败，已有数据可能过期。请检查管理服务。";
  }
}
function go(i){
  if(i!==1)ParkingBoard.reset();
  view=i;
  $("content").classList.remove("monOld");
  $("screenList").hidden=i!==6;
  $("footnote").hidden=i>=6;
  $("auto").parentElement.lastChild.textContent=i===7?"每 60 秒刷新":"每 30 秒刷新";
  scheduleRefresh();
  $("stamp").textContent="";
  if(i===6)resetScreens();
  page=1;
  filters=i===3?{result:"STALE"}:{};
  $("search").reset();
  $("result").value=filters.result||"";
  $("result").disabled=i===3;
  $("filters").hidden=i<2||i>=5;
  $("archive").parentElement.hidden=i!==2;
  $("manage").hidden=i!==5;
  $("notice").hidden=true;
  for(const k of ["lot","result"])$(k).parentElement.hidden=i===4;
  for(const k of ["errorLot","code"])$(k).parentElement.hidden=i!==4;
  $("title").textContent=names[i];
  [...nav.children].forEach((el,j)=>el.classList.toggle("on",j===i));
  $("content").replaceChildren();
  $("top").replaceChildren();
  refresh();
}
document.onclick=e=>{
  const b=e.target.closest("button");
  if(!b)return;
  const {view:v,step,row}=b.dataset;
  if(v!==undefined)go(+v);
  if(step){page+=+step;refresh()}
  if(row!==undefined){
    const r=rows[row];
    if(view===4){
      const obj=JSON.parse(r.body);
      $("detail").innerHTML=`<p>${time(r.received)} · HTTP ${r.status} · ${esc(r.code)}</p><p>${esc(r.reason)}</p><small>仅保留允许展示的业务字段</small><pre>${Object.keys(obj).length?esc(JSON.stringify(obj,null,2)):"未保留业务内容"}</pre>`;
      dialog.showModal();
      return;
    }
    $("detail").innerHTML=`<p>${outcome(r)}　${r.outcome} · 接收于 ${time(r.received)}</p>
    <small>入库业务 JSON（保留源时间原文及其时区，非原始 HTTP 报文）</small><pre>${esc(JSON.stringify(JSON.parse(r.body),null,2))}</pre>`;
    dialog.showModal();
  }
};
$("close").onclick=()=>dialog.close();
$("refresh").onclick=refresh;
$("clear").onclick=()=>go(view);
$("search").onsubmit=e=>{
  e.preventDefault();
  filters=Object.fromEntries(["lot","start","end","result"].map(k=>[k,$(k).value]));
  if(view===2)filters.archive=$("archive").value;
  if(view===4)filters={lot:$("errorLot").value.trim(),code:$("code").value,start:filters.start,end:filters.end};
  page=1;
  refresh();
};
let refreshTimer;
function scheduleRefresh(){
  clearInterval(refreshTimer);
  refreshTimer=setInterval(()=>{if(!$("shell").hidden&&$("auto").checked&&!document.hidden)refresh()},view===7?60000:30000);
}
const post=(url,data)=>fetch(url,{method:"POST",headers:{"X-Demo-UI":"1","Content-Type":"application/json"},body:JSON.stringify(data)});
function showLogin(first){
  $("panel").close();
  $("panel").replaceChildren();
  $("lotRows").replaceChildren();
  resetScreens();
  dataSet=null;
  ++seq;
  setup=first;
  rows=[];
  dialog.close();
  for(const k of ["content","top","detail","message","stamp","error"])$(k).replaceChildren();
  $("lot").options.length=1;
  $("shell").hidden=true;
  $("auth").hidden=false;
  $("welcome").textContent="管理员登录";
  $("submit").textContent=first?"设置密码并进入":"登录";
  $("password").autocomplete=first?"new-password":"current-password";
}
function enter(){
  $("auth").hidden=true;
  $("shell").hidden=false;
  go(0);
}
$("login").onsubmit=async e=>{
  e.preventDefault();
  try{
    const r=await post("/demo/login",{user:$("user").value,password:$("password").value,setup});
    if(r.ok)enter();
    else $("message").textContent=r.status===429?"尝试过多，请一分钟后重试":"登录失败，请核对密码或刷新页面";
  }catch{$("message").textContent="无法连接管理服务"}
  finally{$("password").value=""}
};
$("logout").onclick=async()=>{
  try{if(!(await post("/demo/logout",{})).ok)throw Error();showLogin(false)}
  catch{$("error").textContent="退出失败，请重试"}
};
window.addEventListener("DOMContentLoaded",()=>fetch("/demo/state").then(r=>r.json()).then(s=>{
  if(s.production){
    document.querySelector("header .tag").textContent="正式管理";
    document.querySelector("header .tag").className="tag";
    document.querySelector("#auth p").textContent="正式接收管理 · 仅限授权管理员";
    $("password").parentElement.firstChild.textContent="管理员密码";
  }
  s.signed?enter():showLogin(s.setup);
})
.catch(()=>{showLogin(false);$("message").textContent="无法获取登录状态，请刷新页面"}));
