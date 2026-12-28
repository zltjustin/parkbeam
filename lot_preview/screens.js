"use strict";
let inventory=null;
const screenStatus=r=>r.online==null?"未知":r.online?"在线":"离线";
function resetScreens(){
  inventory=null;
  for(const k of ["sq","ss"])$(k).value="";
  for(const k of ["sb","sp","screenRows"])$(k).replaceChildren();
}
const lotLabel=l=>l.id+" · "+l.name+(l.enabled?"":"（停用）");
function renderScreens(d){
  inventory=d;
  const n=d.rows.length,on=d.rows.filter(r=>r.online).length,b=d.rows.filter(r=>r.lot).length;
  $("stamp").textContent="设备服务商快照 · 时长估算截至表内最晚时间 "+d.reference+"，非实时";
  $("top").innerHTML='<div class="cards">'+card("屏幕总数",n,"按设备编号去重")+
    card("导出时在线",on,"离线 "+d.rows.filter(r=>r.online===false).length+" · 未知 "+d.rows.filter(r=>r.online==null).length+" 块")+card("已绑定",b,"未绑定 "+(n-b)+" 块")+
    card("待补点位",d.rows.filter(r=>!r.site).length,"尚未填写安装位置")+"</div>";
  function choices(k,options){
    const el=$(k),v=el.value;
    el.replaceChildren(...options.map(([a,b])=>new Option(b,a)));
    if(options.some(([a])=>a===v))el.value=v;
  }
  choices("sb",[["","全部绑定"],["!","未绑定"],["+","已绑定"],...d.lots.map(l=>[l.id,lotLabel(l)])]);
  choices("sp",[["","全部规格"],...[...new Set(d.rows.map(r=>r.spec))].map(s=>[s,s])]);
  drawScreens();
}
function drawScreens(){
  if(!inventory)return;
  const q=$("sq").value.trim().toLowerCase(),b=$("sb").value;
  const list=inventory.rows.filter(r=>[r.id,r.site,r.position].some(v=>v.toLowerCase().includes(q))&&
    (!$("ss").value||$("ss").value===(screenStatus(r)))&&
    (!$("sp").value||$("sp").value===r.spec)&&
    (!b||(b==="!"?!r.lot:b==="+"?!!r.lot:r.lot===b)));
  const max=Math.max(1,Math.ceil(list.length/10));
  page=Math.min(max,Math.max(1,page));
  const body=list.slice((page-1)*10,page*10).map(r=>{
    const l=inventory.lots.find(l=>l.id===r.lot);
    return tr('<b>'+r.id+'</b>', '<b>'+esc(r.site||"—")+'</b><small>'+esc(r.position)+'</small>',
      esc(r.spec)+(r.id==="800104"?'<small class="off">规格待核实</small>':""),
      tag(screenStatus(r),r.online?"":r.online===false?"warn":"gray"),
      r.down?esc(r.down)+'<small class="off">至少约 '+spanText(stampMs(r.down),stampMs(inventory.reference))+'</small>':'—',l?esc(lotLabel(l)):tag("未绑定","gray"),
      (typeof Display==="undefined"?"":'<button class="link" data-display="'+r.id+'">显示参数</button>')+'<button class="link" data-edit="'+r.id+'">档案</button><button class="link" data-log="'+r.id+'">离线记录</button><button class="link" data-bind="'+r.id+'">'+(l?"改绑 / 解绑" :"绑定")+'</button><button class="link off" data-remove="'+r.id+'">删除</button>' );
  }).join("");
  $("screenRows").innerHTML='<div class="lotlist" style="overflow:auto">'+
    (body?table("设备编号|安装点位 / 屏位|屏幕规格|快照状态|下线时间 / 时长|指引停车场|操作",body):'<p class="pad muted">没有匹配的屏幕，请调整筛选条件。</p>')+
    '</div><footer><small>共 '+list.length+' 块 · 每页 10 块</small><div class="tools"><button data-turn="-1" '+(page===1?"disabled":"")+'>上一页</button>'+page+' / '+max+
    '<button data-turn="1" '+(page>=max?"disabled":"")+'>下一页</button></div></footer>';
}
for(const k of ["sq","sb","sp","ss"])$(k).oninput=()=>{page=1;drawScreens()};
$("resetScreen").onclick=()=>{for(const k of ["sq","sb","sp","ss"])$(k).value="";page=1;drawScreens()};
$("screenRows").onclick=e=>{
  const display=e.target.closest("button")?.dataset.display;
  if(display)return Display.select("SIM-"+display);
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
    <p class="muted">每块屏幕只指引一个停车场。保存仅更新本地关联，不会改变现场显示。</p>`:
    `<p>${esc(r.model)}　·　${esc(r.spec)}　·　导出时${screenStatus(r)}</p>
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
    notice(r.id+(bind?(data.lot?" 已绑定至 "+data.lot:" 已解绑"):" 档案已保存")+" · 仅本地预览");
    await refresh();
  });
};


async function changeScreen(url,data,message){
  const res=await post(url,data);
  if(res.status===401)return showLogin(false);
  if(!res.ok)throw Error([400,409].includes(res.status)?(await res.json()).detail:"请检查设备编号及输入内容");
  panel.close();
  $("resetScreen").click();
  notice(message+" · 仅本地预览");
  await refresh();
}
$("addScreen").onclick=()=>form("新增屏幕",`
  <div class="formgrid"><label class="wide">设备服务商设备编号<input id="deviceId" required inputmode="numeric" pattern="[0-9]{1,20}" maxlength="20" placeholder="请输入数字编号，保留前导零"></label>
  <label>安装点位<input id="newSite" maxlength="80"></label>
  <label>屏位<input id="newPos" maxlength="40"></label></div>
  <p class="muted">新增后默认未绑定。导出表中没有的设备，在线状态和规格待核实。</p>`,
  "确认新增",()=>changeScreen("/demo/screens",{id:$("deviceId").value,site:$("newSite").value,position:$("newPos").value},$("deviceId").value+" 已新增"));

function deleteScreen(r){
  if(r.lot)return openPanel("暂不能删除",`<p>设备 ${r.id} 正在指引停车场 ${esc(r.lot)}，请先通过“改绑 / 解绑”解除绑定。</p>`);
  form("删除屏幕 · "+r.id,`<p>仅移除本地档案，不删除设备服务商设备，不影响现场显示。重新添加时需重新填写点位和备注。</p>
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
  const path="/demo/outages/"+r.id;
  const snapshot=r.down?table("设备服务商下线时间|恢复时间|估算时长",tr(esc(r.down),"导出时仍离线","至少约 "+spanText(stampMs(r.down),stampMs(inventory.reference)))):
    '<p class="muted">无可用的下线时间，无法推断此前离线次数。</p>';
  openPanel("离线记录 · "+r.id,`<h3>模拟设备快照</h3>${snapshot}
    <p class="muted">按北京时间解读，参考表内最晚时间 ${esc(inventory.reference)}。快照无法确认此后是否恢复。</p>
    <div class="line"><h3>本地模拟记录</h3><button id="toggleOutage" disabled>读取中</button></div>
    <p class="muted">仅演示本机记录过程，服务重启后清空。不会改变设备服务商快照。</p>
    <div id="outageRows"></div><p id="outageError" role="alert"></p>`,true);
  const toggle=$("toggleOutage"),box=$("outageRows"),err=$("outageError");
  let timer;
  panel.addEventListener("close",()=>clearInterval(timer),{once:true});
  async function read(){
    clearInterval(timer);
    toggle.disabled=true;
    err.textContent="";
    const res=await fetch(path);
    if(res.status===401)return showLogin(false);
    if(!res.ok)throw Error();
    const {rows,now}=await res.json();
    if(!toggle.isConnected||!panel.open)return;
    const open=rows.length>0&&!rows[0].ended;
    toggle.textContent=open?"模拟恢复在线":"模拟离线";
    toggle.className=open?"primary":"";
    toggle.disabled=false;
    const base=performance.now();
    const draw=()=>{
      if(!toggle.isConnected)return clearInterval(timer);
      box.innerHTML=rows.length?table("首次发现离线|发现恢复|持续时长",rows.map(o=>tr(
        time(o.started),o.ended?time(o.ended):tag("离线中","warn"),
        spanText(Date.parse(o.started),o.ended?Date.parse(o.ended):Date.parse(now)+performance.now()-base)
      )).join("")):'<p class="muted">暂无模拟记录</p>';
    };
    draw();
    if(open)timer=setInterval(draw,1000);
    toggle.onclick=async()=>{
      toggle.disabled=true;
      try{
        const res=await post(path,{online:open});
        if(res.status===401)return showLogin(false);
        if(!res.ok)throw Error();
        await read();
      }catch{err.textContent="操作未确认，请关闭后重新查看。"}
    };
  }
  try{await read()}catch{err.textContent="读取失败，请重新打开。"}
}
