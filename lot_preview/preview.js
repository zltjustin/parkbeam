"use strict";
const $ = id => document.getElementById(id);
const dialog = document.querySelector("dialog");
const names = ["运行概览","停车场实时数据","接收历史","异常检查","错误请求日志"];
const paths = ["M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
"M2 12h5l3-8 4 16 3-8h5","M3 11a9 9 0 1 1 2 7 M3 4v7h6 M12 7v6l4 2",
"M12 3L2 21h20z M12 9v5 M12 16v2"];
paths.push("M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4");
names.push("停车场管理");
paths.push("M3 3h18v18H3z M9 17V7h4a3 3 0 0 1 0 6H9");
names.push("屏幕管理");
paths.push("M2 4h20v13H2z M12 17v4 M7 21h10");
const hasDisplay=!!document.querySelector('script[src="/display.js"]');
if(hasDisplay){
names.push("屏幕参数测试","发布记录","发布监控");
paths.push("M3 4h18v16H3z M6 9h12 M6 15h12 M10 7v4 M15 13v4","M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4","M2 12h5l3-8 4 16 3-8h5");
}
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
function realtime(d){
  const body=Object.entries(d.lots).map(([id,name])=>{
    const r=d.current[id], b=r&&JSON.parse(r.body);
    const info=d.registry.find(l=>l.id===id);
    return tr(esc(id),esc(name)+(info.enabled?"":" "+tag("已停用","gray")),`<span class="num">${b?.freeCount??"—"}</span>`,status(b),
      change(b,r?.previous),time(r?.observed),time(r?.received),age(d.now,r?.received));
  }).join("");
  return '<section><div class="line pad"><h2>停车场最新状态</h2><small>余位变化与上一条已更新事件比较</small></div>'+
    table("编号|停车场名称|余位|运营状态|余位变化|平台采集时间|服务器接收时间|距更新",body)+
    '<div class="pad muted">独立核实情况　·　暂无核实记录。待初始化、关闭和无法确认均不计为零余位。</div></section>';
}
function history(d){
  rows=d.rows;
  const body=rows.map((r,i)=>{
    const b=JSON.parse(r.body);
    return tr(time(r.received),esc(r.lot+" "+(d.lots[r.lot]||"")),esc(r.id),b.freeCount??"—",status(b),
      time(r.observed),outcome(r),`<button class="link" data-row="${i}">查看 JSON</button>`);
  }).join("");
  const max=Math.max(1,Math.ceil(d.total/10));
  return '<section><div class="line pad"><h2>入库事件</h2><small>按首次接收时间倒序 · 不含重复请求</small></div>'+
    table("服务器接收时间|停车场|事件编号|余位|状态|平台采集时间|处理结果|详情",body)+
    `<footer><small>共 ${d.total} 条 · 每页 10 条</small><div class="tools"><button data-step="-1" ${page===1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
}
function renderErrors(d){
  rows=d.rows;
  $("stamp").className="";
  $("stamp").textContent="刷新于 "+time(d.now).slice(11);
  $("top").innerHTML=`<section class="pad">本地模拟错误 · 已保留 ${d.retained} / 100 条。未连接正式错误库。</section>`;
  const body=rows.map((r,i)=>tr(time(r.received),esc(r.lot||"—"),tag(r.status,"warn"),
    esc(r.code),esc(r.reason),`<button class="link" data-row="${i}">查看详情</button>`)).join("");
  const max=Math.max(1,Math.ceil(d.total/10));
  $("content").innerHTML='<section>'+table("接收时间|停车场编号|HTTP|错误码|原因|脱敏数据",body)+
    `<footer><small>筛选结果 ${d.total} 条 · 每页 10 条</small><div class="tools"><button data-step="-1" ${page===1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
}
function render(d){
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
  const count=Object.keys(d.current).length;
  $("top").innerHTML=view===0?'<div class="cards">'+
    card("接收服务",d.snapshot?(delayed?"待核实":({active:"运行中",inactive:"已停止",failed:"失败",activating:"启动中"})[d.service]||"待核实"):"未连接",d.snapshot?"采集时的进程状态":"预览不探测正式服务")+
    card("已接入停车场",count+" / "+Object.keys(d.lots).length,"已有基线 / 已配置")+
    card("今日入库",d.today,"含迟到事件，按事件去重")+
    card("最近接收",d.last?time(d.last).slice(11):"—",time(d.last).slice(0,10))+
    card("今日迟到",d.stale,"已入库，未覆盖最新值")+'</div>':
    view===3?`<section class="line pad"><span>下方为迟到或乱序事件（STALE）。格式错误、未授权等请求请查错误日志。</span><button data-view="4">错误请求日志</button></section>`:"";
  $("content").innerHTML=view<2?realtime(d)+(view===0?
    '<section class="line pad"><div><h2>接收核查</h2><small>查询历史事件、业务 JSON 和迟到记录</small></div><div class="tools"><button data-view="2">接收历史</button><button data-view="3">异常检查</button></div></section>':""):history(d);
}
async function refresh(){
  const ticket=++seq;
  if(view>=7)return Display.refresh(ticket);
  try{
    const r=await fetch((view===6?"/demo/screens?":view===5?"/demo/lots?":view===4?"/demo/errors?":"/demo/data?")+new URLSearchParams({...filters,page}),{signal:AbortSignal.timeout(8000)});
    if(ticket!==seq)return;
    if(r.status===401)return showLogin(false);
    if(!r.ok)throw Error(r.status===400?"请检查起止时间，截止时间须晚于起始时间。":"");
    const d=await r.json();
    if(ticket!==seq)return;
    render(d);
    $("error").textContent="";
  }catch(e){
    if(ticket===seq)$("error").textContent=e.message.startsWith("请检查")?e.message:"刷新失败，已有数据可能过期。请检查本地服务。";
  }
}
function go(i){
  view=i;
  $("screenList").hidden=i!==6;
  $("footnote").hidden=i>=6;
  $("error").textContent="";
  if(hasDisplay)Display.leave();
  $("auto").parentElement.hidden=i===6||i===7;
  $("stamp").textContent="";
  if(i===6)resetScreens();
  page=1;
  filters=i===3?{result:"STALE"}:{};
  $("search").reset();
  $("result").value=filters.result||"";
  $("result").disabled=i===3;
  $("filters").hidden=i<2||i>=5;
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
  if(view===4)filters={lot:$("errorLot").value.trim(),code:$("code").value,start:filters.start,end:filters.end};
  page=1;
  refresh();
};
setInterval(()=>{if(view!==6&&view!==7&&!$("shell").hidden&&$("auto").checked&&!document.hidden)refresh()},30000);
const post=(url,data)=>fetch(url,{method:"POST",headers:{"X-Demo-UI":"1","Content-Type":"application/json"},body:JSON.stringify(data)});
function showLogin(first){
  if(hasDisplay)Display.reset();
  $("panel").close();
  $("panel").replaceChildren();
  $("lotRows").replaceChildren();
  resetScreens();
  ++seq;
  setup=first;
  rows=[];
  dialog.close();
  for(const k of ["content","top","detail","message","stamp","error"])$(k).replaceChildren();
  $("lot").options.length=1;
  $("shell").hidden=true;
  $("auth").hidden=false;
  $("welcome").textContent=first?"设置预览管理员密码":"管理员登录";
  $("submit").textContent=first?"设置密码并进入":"登录";
  $("password").autocomplete=first?"new-password":"current-password";
}
function enter(){
  $("auth").hidden=true;
  $("shell").hidden=false;
  go(hasDisplay?7:6);
}
$("login").onsubmit=async e=>{
  e.preventDefault();
  try{
    const r=await post("/demo/login",{user:$("user").value,password:$("password").value,setup});
    if(r.ok)enter();
    else $("message").textContent=r.status===429?"尝试过多，请一分钟后重试":"登录失败，请核对密码或刷新页面";
  }catch{$("message").textContent="无法连接本地服务"}
  finally{$("password").value=""}
};
$("logout").onclick=async()=>{
  try{if(!(await post("/demo/logout",{})).ok)throw Error();showLogin(false)}
  catch{$("error").textContent="退出失败，请重试"}
};
window.addEventListener("DOMContentLoaded",()=>fetch("/demo/state").then(r=>r.json()).then(s=>{
  if(s.production){
    document.querySelector("header .tag").textContent="正式接收 · 只读";
    document.querySelector("header .tag").className="tag";
    document.querySelector("#auth p").textContent="正式接收管理 · 仅限授权管理员";
    $("password").parentElement.firstChild.textContent="管理员密码";
  }
  s.signed?enter():showLogin(s.setup);
})
.catch(()=>{showLogin(false);$("message").textContent="无法获取登录状态，请刷新页面"}));
