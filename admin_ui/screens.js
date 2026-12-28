"use strict";
let inventory=null;
const screenStatus=r=>r.online==null?"未知":r.online?"在线":"离线";
// Exact initial observation shared by the fourteen offline devices at cutover.
const initialObservation="2000-01-01T00:00:00+00:00";
function outageStart(r,observed){
  if(r.down && observed===initialObservation)
    return {label:esc(r.down),ms:stampMs(r.down),source:"设备服务商原表"};
  return {label:time(observed),ms:Date.parse(observed),source:"系统监测"};
}
function recentOutageCell(r,d){
  if(d.unreadable)return tag("暂不可读","gray");
  const o=r.recentOutage;
  if(!o)return '<span class="muted">—</span>';
  const start=outageStart(r,o.started);
  const note=o.ended?"恢复 "+time(o.ended):"未确认恢复";
  const more=(o.gap?" · 监测有空档":"")+(start.source==="设备服务商原表"?" · 原表起算":"");
  return '<button class="link" data-log="'+r.id+'" title="查看离线记录" style="padding:0;color:'+
    (o.ended?"#98500c":"#b42318")+'">'+start.label+'</button><small>'+note+more+'</small>';
}
function compareSnapshot(r){
  if(r.online==null||(!r.down&&!r.up))return "无法对比";
  if(r.down)return r.online?"离线转在线":"两次均离线";
  return r.online?"两次均在线":"在线转离线";
}
function resetScreens(){
  inventory=null;
  for(const k of ["sq","ss"])$(k).value="";
  for(const k of ["sb","sp","screenRows"])$(k).replaceChildren();
}
const lotLabel=l=>l.id+" · "+l.name+(l.enabled?"":"（停用）");
const reasons={limited:"设备服务商限流或账号锁定",account:"设备服务商账号或密码错误",clock:"本机时钟倒退",auth:"登录或认证失败",http:"查询响应失败",network:"查询未完成",length:"报文长度异常",format:"数据格式异常",duplicate:"重复编号",empty_online:"在线列表为空",empty_all:"设备全集为空",subset:"在线编号不属于全集",inventory:"设备清单变化待核",jump:"批量变化待核",unverified:"可信基准待核",inconsistent:"基准与状态不符"};
function syncHistory(d){
  const records=(d.sync_history||[]).slice(0,10);
  const h=d.health, latest=records[0];
  const mode=r=>({manual:"手动",auto:"自动",retry:"重试",relogin:"手动重登"})[r.mode]||(r.manual?"手动":"自动");
  const result=r=>r.ok?tag("成功"):tag("失败","warn");
  function note(r){
    const action=({login:"登录",renew:"续登",fallback:"续登失败，沿用旧凭证",relogin:"异常后重登"})[r.action];
    if(!r.ok)return (action?action+" · ":"")+(reasons[r.reason]||"未记录原因");
    return action||(r.mode==="retry"?"同步恢复":"正常查询");
  }
  const list=items=>items.length?table("完成时间（北京）|方式|结果|说明|设备服务商设备|在线|离线",
    items.map(r=>tr(time(r.finished),esc(mode(r)),result(r),esc(note(r)),r.ok?r.total:"—",r.ok?r.online:"—",r.ok?r.total-r.online:"—")).join("")):"";
  const connection=d.unreadable||!h?"状态待确认":h.limited?"登录冷却中":h.login_failures?"续登异常":d.failed||Date.parse(d.now)-Date.parse(d.success)>690000?"同步异常":"正常";
  const warn=h?.error?" · "+esc(reasons[h.error]||"登录失败"):"";
  const retry=h?.failures||h?.login_failures;
  const info=h?'<div class="tools pad"><span>上次登录 '+time(h.login)+'</span><span>预计到期 '+time(h.expires)+'</span><span>计划续登 '+time(h.renew)+'</span><span>连续同步失败 '+Number(h.failures)+' 次</span><span>连续登录失败 '+Number(h.login_failures)+' 次</span><span>最近恢复 '+time(h.recovered)+'</span></div>':"";
  const last=latest?time(latest.finished)+"　"+esc(mode(latest))+" "+result(latest):"暂无记录";
  return '<section><details id="syncLog" '+($("syncLog")?.open?"open":"")+'><summary style="cursor:pointer;padding:12px 20px">同步记录　<small>最近 10 次　</small>'+last+
    '　设备服务商连接 '+tag(connection,connection==="正常"?"":"warn")+warn+(h?"　<small>"+(retry?"下次重试 ":"下次查询 ")+time(h.next)+"</small>":"")+
    '</summary>'+info+list(records.slice(0,5))+(records.length>5?'<details id="olderSync" '+($("olderSync")?.open?"open":"")+'><summary style="cursor:pointer;padding:12px 20px">更早记录</summary>'+list(records.slice(5))+'</details>':"")+
    '<div class="pad muted">登录有效期 2 小时，提前 30 分钟续登。失败时保留上次可信状态。短时间内的重复请求会合并。</div></details></section>';
}
function renderScreens(d){
  inventory=d;
  const n=d.rows.length,on=d.rows.filter(r=>r.online).length,b=d.rows.filter(r=>r.lot).length;
  const off=d.rows.filter(r=>r.online===false).length;

  const attempt=d.sync_history?.[0]?.finished, a=d.alert;
  const ageMs=Date.parse(d.now)-Date.parse(d.success||a?.first);
  const escalate=a?.auto>=3||ageMs>=1800000;
  const msg=d.unreadable?"监测数据暂不可读":(escalate?"升级提醒 · 请人工核对设备服务商和现场 · ":"")+
    (d.verified===false?"无可信基准 · ":"")+(a?"同步异常，设备状态未更新 · "+(reasons[a.reason]||"待核")+" · 自动异常 "+a.auto+" 次 · ":"")+
    (ageMs>690000?"同步延迟 · ":"")+"最近尝试 "+time(attempt)+" · 上次可信同步 "+time(d.success);
  const stale=d.failed||!d.success||Date.parse(d.now)-Date.parse(d.success)>(600+90)*1000;
  $("stamp").className=stale?"tag warn":"";
  $("stamp").textContent="每 5 分钟自动同步 · "+msg;
  $("top").innerHTML='<div class="cards">'+card("屏幕总数",n,"状态未知 "+(n-on-off)+" 块")+
    card("在线屏幕",d.success?on:"—","上次可信状态")+card("离线屏幕",d.success?off:"—","截至上次可信同步")+
    card("已绑定",b,"已指定停车场")+card("未绑定",n-b,"待分配")+"</div>"+syncHistory(d);
  function choices(k,options){
    const el=$(k),v=el.value;
    el.replaceChildren(...options.map(([a,b])=>new Option(b,a)));
    if(options.some(([a])=>a===v))el.value=v;
  }
  choices("sb",[["","全部绑定"],["!","未绑定"],["+","已绑定"],...d.lots.map(l=>[l.id,lotLabel(l)])]);
  choices("sp",[["","全部规格"],...[...new Set(d.rows.map(r=>r.spec))].map(s=>[s,s])]);
  const selectedStatus=$("ss").value;
  const groups=["两次均离线","在线转离线","离线转在线","两次均在线","无法对比"];
  $("ss").options.length=4;
  for(const g of groups){
    const count=d.rows.filter(r=>compareSnapshot(r)===g).length;
    $("ss").add(new Option(g+" ("+count+")",g));
  }
  $("ss").value=selectedStatus;
  drawScreens();
}
function drawScreens(include=()=>true){
  if(!inventory)return;
  const q=$("sq").value.trim().toLowerCase(),b=$("sb").value;
  const list=inventory.rows.filter(r=>include(r)&&[r.id,r.site,r.position].some(v=>v.toLowerCase().includes(q))&&
    (!$("ss").value||$("ss").value===screenStatus(r)||$("ss").value===compareSnapshot(r))&&
    (!$("sp").value||$("sp").value===r.spec)&&
    (!b||(b==="!"?!r.lot:b==="+"?!!r.lot:r.lot===b)));
  const max=Math.max(1,Math.ceil(list.length/10));
  page=Math.min(max,Math.max(1,page));
  const body=list.slice((page-1)*10,page*10).map(r=>{
    const l=inventory.lots.find(l=>l.id===r.lot);
    const start=r.since?outageStart(r,r.since):null;
    return tr('<b>'+r.id+'</b>', '<b>'+esc(r.site||"—")+'</b><small>'+esc(r.position)+'</small>',
      esc(r.spec)+(r.id==="800104"?'<small class="off">规格待核实</small>':""),
      tag(screenStatus(r),r.online?"":r.online===false?"warn":"gray")+
        "<small>"+compareSnapshot(r)+(r.gap?" · 监测有空档":"")+"</small>",
      recentOutageCell(r,inventory),
      start?start.label+'<small>'+start.source+'</small>':'—',
      start?'<b class="off">'+spanText(start.ms,Date.parse(inventory.success))+'</b>':'—',l?esc(lotLabel(l)):tag("未绑定","gray"),
      '<button class="link" data-edit="'+r.id+'">档案</button><button class="link" data-log="'+r.id+'">离线记录</button><button class="link" data-bind="'+r.id+'">'+(l?"改绑 / 解绑" :"绑定")+'</button><button class="link off" data-remove="'+r.id+'">删除</button>' );
  }).join("");
  $("screenRows").innerHTML='<div class="lotlist" style="overflow:auto">'+
    '<div class="pad muted">最近离线包含近 30 天内已恢复或持续的离线段，点击时间查看详情。— 表示无对应记录。未匹配设备服务商清单的档案状态未知。首次监测时已离线且原表有下线时间的屏幕，按原表起算。恢复后再次离线，按新记录起算。</div>'+
    (body?table("设备编号|安装点位 / 屏位|屏幕规格|状态 / 对比|最近离线时间（30天）|本次离线开始时间|离线时长|指引停车场|操作",body):'<p class="pad muted">没有匹配的屏幕，请调整筛选条件。</p>')+
    '</div><footer><small>共 '+list.length+' 块 · 每页 10 块</small><div class="tools"><button data-turn="-1" '+(page===1?"disabled":"")+'>上一页</button>'+page+' / '+max+
    '<button data-turn="1" '+(page>=max?"disabled":"")+'>下一页</button></div></footer>';
}
for(const k of ["sq","sb","sp","ss"])$(k).oninput=()=>{page=1;drawScreens()};
$("resetScreen").onclick=()=>{for(const k of ["sq","sb","sp","ss"])$(k).value="";page=1;drawScreens()};
$("screenRows").onclick=e=>{
  const {turn,edit,bind,remove,log}=e.target.closest("button")?.dataset||{};
  if(turn){page+=+turn;drawScreens();return}
  const r=inventory.rows.find(r=>r.id===(edit||bind||remove||log));
  if(!r)return;
  const l=inventory.lots.find(l=>l.id===r.lot);
  if(log)return showOutages(r);
  if(remove)return deleteScreen(r);
  const fields=bind?
    `<p>当前指引　${l?esc(lotLabel(l)):"未绑定"}</p><div class="formgrid"><label class="wide">调整后指引<select id="dest">
    <option value="">不绑定停车场</option>${inventory.lots.filter(t=>t.enabled||t.id===r.lot).map(t=>`<option value="${attr(t.id)}" ${r.lot===t.id?"selected":""}>${esc(lotLabel(t))}</option>`).join("")}</select></label></div>
    <p class="muted">每块屏幕只指引一个停车场。保存仅更新平台关联，不会改变现场显示。</p>`:
    `<p>${esc(r.model)}　·　${esc(r.spec)}　·　设备服务商查询 · ${screenStatus(r)}</p>
    ${r.id==="800104"?'<p class="tag warn">该设备规格与常规屏幕不同，请现场核实。</p>':""}
    <div class="formgrid"><label>安装点位<input id="site" maxlength="80" placeholder="道路、路口或杆号" value="${attr(r.site)}"></label>
    <label>屏位<input id="pos" maxlength="40" placeholder="例如 北向第 2 排" value="${attr(r.position)}"></label>
    <label class="wide">维护备注<input id="memo" maxlength="160" value="${attr(r.note)}"></label></div>`;
  form((bind?"停车场绑定":"屏幕档案")+" · "+r.id,fields,bind?"确认变更":"保存档案",async()=>{
    const data={site:r.site,position:r.position,note:r.note,lot:r.lot,previous:r.lot,version:r.version};
    if(bind){
      data.lot=$("dest").value;
      if(data.lot===r.lot)throw Error("请选择新的停车场或解除绑定");
    }else Object.assign(data,{site:$("site").value,position:$("pos").value,note:$("memo").value});
    const res=await post("/demo/screens/"+r.id,data);
    if(res.status===401)return showLogin(false);
    if(!res.ok)throw Error(res.status===409?(await res.json()).detail:"保存失败，请检查输入");
    panel.close();
    notice(r.id+(bind?(data.lot?" 已绑定至 "+data.lot:" 已解绑"):" 档案已保存")+"");
    await refresh();
  });
};


async function changeScreen(url,data,message){
  const res=await post(url,data);
  if(res.status===401)return showLogin(false);
  if(!res.ok)throw Error([400,409].includes(res.status)?(await res.json()).detail:"请检查设备编号及输入内容");
  panel.close();
  $("resetScreen").click();
  notice(message+"");
  await refresh();
}
$("addScreen").onclick=()=>form("新增屏幕",`
  <div class="formgrid"><label class="wide">设备服务商设备编号<input id="deviceId" required inputmode="numeric" pattern="[0-9]{1,20}" maxlength="20" placeholder="请输入设备服务商设备编号"></label>
  <label>安装点位<input id="newSite" maxlength="80"></label>
  <label>屏位<input id="newPos" maxlength="40"></label></div>
  <p class="muted">新增后默认未绑定。导出表中没有的设备，在线状态和规格待核实。</p>`,
  "确认新增",()=>changeScreen("/demo/screens",{id:$("deviceId").value,site:$("newSite").value,position:$("newPos").value},$("deviceId").value+" 已新增"));

function deleteScreen(r){
  if(r.lot)return openPanel("暂不能删除",`<p>设备 ${r.id} 正在指引停车场 ${esc(r.lot)}，请先通过“改绑 / 解绑”解除绑定。</p>`);
  form("删除屏幕 · "+r.id,`<p>仅移除平台档案，不删除设备服务商设备，不影响现场显示。重新添加时需重新填写点位和备注。</p>
    <div class="formgrid"><label class="wide">请输入设备编号 ${r.id} 确认删除<input id="confirmDevice" required autocomplete="off"></label></div>`,
    "确认删除",()=>changeScreen("/demo/screens/"+r.id+"/remove",{version:r.version,confirm:$("confirmDevice").value},r.id+" 已移除"),true);
}

const stampMs=s=>Date.parse(s.replace(" ","T")+"+08:00");
function spanText(start,end){
  const sec=Math.floor((end-start)/1000);
  if(!Number.isFinite(sec)||sec<0)return "时间待核实";
  const mins=Math.floor(sec/60),hours=Math.floor(mins/60);
  if(hours>=24)return Math.floor(hours/24)+" 天 "+hours%24+" 小时";
  if(hours)return hours+" 小时 "+mins%60+" 分钟";
  return mins?mins+" 分 "+sec%60+" 秒":sec+" 秒";
}

async function showOutages(r){
  const headings="起点来源|离线开始时间|发现恢复|离线时长";
  openPanel("离线记录 · "+r.id,`<p>${compareSnapshot(r)} · 截至 ${time(inventory.success)}（北京时间）</p>
    <p class="muted">最近 100 条记录。原表起算的时长包含系统上线前未监测的时段，无法确认期间是否曾恢复。</p>
    <div id="episodes">读取中…</div>`,true);
  const box=$("episodes"),last=inventory.success;
  try{
    const res=await fetch("/demo/outages/"+r.id);
    if(res.status===401)return showLogin(false);
    if(!res.ok)throw Error();
    const rows=await res.json();
    const body=rows.map(o=>{
      const start=outageStart(r,o.started);
      return tr(start.source+(o.gap?" · 监测有空档，连续性未核实":""),start.label,o.ended?time(o.ended):tag("未确认恢复","warn"),
        spanText(start.ms,Date.parse(o.ended||last)));
    }).join("");
    box.innerHTML=body?table(headings,body):"暂无离线记录";
  }catch{box.textContent="监测记录读取失败，请重试。"}
}
$("syncScreens").onclick=()=>requestVendor(false);
$("vendorLogin").onclick=()=>requestVendor(true);
async function requestVendor(force){
  if(inventory?.health?.limited && Date.parse(inventory.health.next)>Date.now())
    return notice("设备服务商登录冷却中，请等待 "+time(inventory.health.next),true);
  try{
    const r=await post(force?"/demo/screen-relogin":"/demo/screen-refresh",{});
    if(r.status===401)return showLogin(false);
    if(!r.ok)throw Error();
    $("syncLog").open=true;
    notice(force?"已请求设备服务商重新登录并查询，请查看同步记录。":"已提交查询，请查看下方同步记录中的手动结果。");
    for(const delay of [4000,14000,28000])setTimeout(()=>{if(view===6&&!$("shell").hidden)refresh()},delay);
  }catch{notice("请求失败，请重试",true)}
};
