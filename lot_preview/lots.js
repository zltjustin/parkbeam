"use strict";
const panel=$("panel");
let dataSet=null;
const attr=value=>esc(value??"").replaceAll('"',"&quot;");
const authority=l=>l.enabled?tag("已启用"):tag("已停用","gray");
const latest=l=>dataSet.current[l.id];
const sample=l=>latest(l)?JSON.parse(latest(l).body):null;
const notice=(text,warn=false)=>{
  $("notice").className="tag"+(warn?" warn":"");
  $("notice").textContent=text;
  $("notice").hidden=false;
};
function renderLots(d){
  dataSet=d;
  $("stamp").textContent="刷新于 "+time(d.now).slice(11);
  const list=d.registry;
  const metric=(name,value,unit)=>`<div><small>${name}</small><strong>${value}<small>${unit}</small></strong></div>`;
  $("top").innerHTML=(d.fallback?'<p class="tag warn">配置库读取失败，沿用上次有效授权，暂不可编辑。</p>':"")+
    '<section class="summary">'+metric("停车场总数",list.length,"个")+
    metric("已启用接收",list.filter(l=>l.enabled).length,"个")+
    metric("启用后待初始化",list.filter(l=>l.enabled&&!latest(l)).length,"个")+
    metric("关联诱导屏",list.reduce((sum,l)=>sum+l.screens,0),"块 · 示例")+'</section>';
  drawList();
}
function drawList(){
  if(!dataSet)return;
  const word=$("findLot").value.trim().toLowerCase(), permit=$("permit").value;
  const list=dataSet.registry.filter(l=>(!permit||String(l.enabled)===permit)&&
    [l.id,l.name,l.address].some(v=>v.toLowerCase().includes(word)));
  const body=list.map(l=>{
    const b=sample(l);
    const action=(op,label,cls="")=>`<button class="link ${cls}" data-op="${op}" data-id="${attr(l.id)}">${label}</button>`;
    const received=time(latest(l)?.received);
    return tr(esc(l.id),`<b title="${attr(l.name)}">${esc(l.name)}</b><small title="${attr(l.address)}">${esc(l.address||"地址未填写")}</small>`,
      `<span class="num">${b?.freeCount??"—"}</span> / ${l.capacity??"—"}`,
      status(b),received==="—"?"—":received.slice(11)+"<small>"+received.slice(0,10)+"</small>",
      l.screens+" 块",authority(l),action("details","详情")+action("edit","编辑")+
      action("toggle",l.enabled?"停用":"启用",l.enabled?"off":"")+
      (dataSet.canDelete?action("remove","删除","off"):""));
  }).join("");
  $("lotRows").innerHTML='<div class="lotlist">'+table("编号|停车场 / 地址|最近余位 / 总数|运营状态|最近接收|关联屏幕|接收授权|操作",body).replace("暂无符合条件的事件","暂无匹配的停车场")+'</div>'+
    `<footer><small>共 ${list.length} 个停车场 · 停用后保留上次数据</small><small>${dataSet.backup?"已自动备份上一次配置":"首次修改前将自动备份"} · 授权仅在本地生效</small></footer>`;
}
$("findLot").oninput=drawList;
$("permit").onchange=drawList;
function openPanel(title,body,wide=false){
  panel.className=wide?"wide":"";
  panel.innerHTML=`<div class="line"><h2 id="panelTitle">${title}</h2><button type="button" data-cancel>关闭</button></div>${body}`;
  if(!panel.open)panel.showModal();
}
function form(title,fields,submit,fn,danger=false){
  openPanel(title,`<form id="lotForm">${fields}<div role="alert" id="formError"></div>
    <footer><button type="button" data-cancel>取消</button><button class="${danger?"danger":"primary"}">${submit}</button></footer></form>`);
  $("lotForm").onsubmit=async e=>{
    e.preventDefault();
    const button=e.currentTarget.querySelector("footer button:last-child");
    button.disabled=true;
    try{await fn()}
    catch(err){if($("formError"))$("formError").textContent=err.message||"操作失败，请重试"}
    finally{button.disabled=false}
  };
}
panel.onclick=e=>{if(e.target.closest("[data-cancel]"))panel.close()};
const editable=l=>({id:l.id,name:l.name,address:l.address,capacity:l.capacity,note:l.note,
  enabled:Boolean(l.enabled),version:l.version});
async function save(l){
  const r=await post(l.version?"/demo/lots/"+encodeURIComponent(l.id):"/demo/lots",l);
  if(r.status===401)return showLogin(false);
  const response=await r.json();
  if(!r.ok)throw Error(typeof response.detail==="string"?response.detail:"请检查编号、名称和车位数。");
  panel.close();
  $("findLot").value=$("permit").value="";
  await refresh();
  notice(`${l.id} ${l.name} 已保存，接收授权已${l.enabled?"启用":"停用"}。`);
}
function edit(l){
  const input=(id,name,val,opts="")=>`<label>${name}<input id="${id}" value="${attr(val)}" ${opts}></label>`;
  form(l?"编辑停车场":"新增停车场",`<div class="formgrid">
    ${input("key","停车场编号 *",l?.id,'required maxlength="64" pattern="[A-Za-z0-9_\\-]+" title="使用字母、数字、下划线或短横线" placeholder="例如 003" '+(l?"readonly":""))}
    ${input("lotName","停车场名称 *",l?.name,'required maxlength="80" placeholder="请输入停车场名称"')}
    <div class="wide">${input("address","地址",l?.address,'maxlength="160"')}</div>
    ${input("capacity","总车位数（选填）",l?.capacity,'type="number" min="1" max="2147483647" placeholder="不确定时可留空"')}
    <label>接收授权<select id="enable"><option value="0">停用</option><option value="1" ${l?.enabled?"selected":""}>启用</option></select></label>
    <div class="wide">${input("note","备注",l?.note,'maxlength="240"')}</div>
    </div><p class="muted">编号保留前导零，创建后不可修改。授权仅控制本地模拟接收，不改变停车场运营状态。</p>`,
    "保存停车场",()=>{
      if(!$("lotName").value.trim())throw Error("请填写停车场名称");
      const item={id:$("key").value,name:$("lotName").value.trim(),address:$("address").value.trim(),
        note:$("note").value.trim(),capacity:$("capacity").value?Number($("capacity").value):null,
        enabled:$("enable").value==="1",version:l?.version||0};
      if(item.enabled!==Boolean(l?.enabled))return confirmPermit(item);
      return save(item);
    });
}
function confirmPermit(item){
  const label=item.enabled?"启用":"停用";
  form(label+"接收授权",`<p><b>${esc(item.id)}　${esc(item.name)}</b></p>
    <p>${item.enabled?"保存后可立即接收本地模拟推送。":"保存后新推送会返回 403，已接收的余位和历史事件将继续保留。"}</p>`,
    "确认"+label,()=>save(item),!item.enabled);
}
function removeLot(l){
  if(l.enabled){
    openPanel("请先停用接收授权",`<p>${esc(l.id)}　${esc(l.name)} 仍在接收数据。停用后可再次选择删除。</p><button id="stopFirst">去停用</button>`);
    $("stopFirst").onclick=()=>confirmPermit({...editable(l),enabled:false});
    return;
  }
  form("删除停车场",`<p><b>${esc(l.id)}　${esc(l.name)}</b></p>
    <p>将从停车场列表和实时数据中移除该场，解除 ${l.screens} 块示例屏幕的关联。保留接收历史和操作记录，编号不能重复使用。</p>
    <label>输入编号 ${esc(l.id)} 确认删除<input id="deleteKey" required autocomplete="off" maxlength="64"></label><br>`,
    "确认删除",async()=>{
      const id=$("deleteKey").value.trim();
      if(id!==l.id)throw Error("编号不一致，请核对前导零。");
      const r=await post("/demo/lots/"+encodeURIComponent(l.id)+"/delete",{id,version:l.version});
      if(r.status===401)return showLogin(false);
      if(!r.ok)throw Error((await r.json()).detail||"删除失败，请刷新后重试。");
      panel.close();
      await refresh();
      notice(`${l.id} ${l.name} 已删除，历史记录已保留。`);
    },true);
}
function details(l){
  const b=sample(l);
  const values=[["停车场编号",esc(l.id)],["停车场名称",esc(l.name)],["地址",esc(l.address||"—")],
    ["接收授权",authority(l)],["运营状态",status(b)],["余位 / 总数",(b?.freeCount??"—")+" / "+(l.capacity??"—")],
    ["平台采集时间",time(latest(l)?.observed)],["最近接收时间",time(latest(l)?.received)],
    ["关联诱导屏",l.screens+" 块（示例绑定）"],["备注",esc(l.note||"—")],["创建时间",time(l.created)],["修改时间",time(l.updated)]];
  openPanel("停车场详情",'<dl>'+values.map(([k,v])=>`<dt>${k}</dt><dd>${v}</dd>`).join("")+
    '</dl><div class="tools"><button id="events">接收历史</button><button class="primary" id="tryOne">模拟推送</button></div>');
  $("events").onclick=()=>{
    panel.close();
    $("lot").replaceChildren(new Option("全部停车场",""),new Option(l.name,l.id));
    go(2);
    $("lot").value=l.id;
    filters={lot:l.id};
    refresh();
  };
  $("tryOne").onclick=()=>simulate(l);
}
function simulate(l){
  if(!dataSet)return;
  form("模拟推送",`<p class="muted">只向本地测试库写入样例，未授权的编号将返回 403。不会连接上游数据平台或现场屏幕。</p>
    <div class="formgrid"><label class="wide">停车场编号<input required maxlength="64" list="choices" id="simKey" value="${attr(l?.id)}" placeholder="选择或输入编号">
    <datalist id="choices">${dataSet.registry.map(r=>`<option value="${attr(r.id)}">${esc(r.name)} · ${r.enabled?"已启用":"已停用"}</option>`).join("")}</datalist></label>
    <label>运营状态<select id="simStatus"><option value="OPEN">开放</option><option value="CLOSED">关闭</option><option value="UNKNOWN">无法确认</option></select></label>
    <label>余位<input id="spaces" required type="number" min="0" max="2147483647" value="20"></label></div>`,"提交模拟数据",async()=>{
      const id=$("simKey").value.trim(),status=$("simStatus").value;
      const spaces=status==="OPEN"?Number($("spaces").value):null;
      const r=await post("/demo/simulate",{id,status,spaces});
      if(r.status===401)return showLogin(false);
      if(r.status!==403&&!r.ok)throw Error("请检查编号、运营状态及余位。");
      panel.close();
      await refresh();
      notice(r.ok?`200 ACCEPTED · ${id} 已更新。`:
        `403 LOT_DENIED · ${id} 未授权，已记入本地错误请求日志。`,!r.ok);
    });
  $("simStatus").onchange=()=>{
    $("spaces").disabled=$("simStatus").value!=="OPEN";
    $("spaces").value=$("spaces").disabled?"":"20";
  };
}
$("actions").onclick=()=>{
  if(!dataSet)return;
  const body=dataSet.actions.map(a=>{
    const old=JSON.parse(a.before)||{}, item=JSON.parse(a.after);
    if(a.action==="删除")return tr(time(a.at),esc(a.actor),esc(a.lot),"删除",esc(old.name));
    const changed=Object.entries({name:"名称",address:"地址",capacity:"总车位",enabled:"授权",note:"备注"})
      .filter(([k])=>old[k]!==item[k]).map(([,name])=>name);
    return tr(time(a.at),esc(a.actor),esc(a.lot),esc(a.action),esc(changed.join("、")||"无字段变化"));
  }).join("");
  openPanel("操作记录",'<p class="muted">北京时间 · 显示最近 100 次本地配置变更</p>'+
    table("操作时间|管理员|编号|操作|变更字段",body).replace("暂无符合条件的事件","本次预览暂无配置变更"),true);
};
$("newLot").onclick=()=>edit(null);
$("tryPush").onclick=()=>simulate(null);
$("lotRows").onclick=e=>{
  const b=e.target.closest("[data-op]");
  if(!b)return;
  const l=dataSet.registry.find(r=>r.id===b.dataset.id);
  if(b.dataset.op==="remove")removeLot(l);
  if(b.dataset.op==="edit")edit(l);
  if(b.dataset.op==="details")details(l);
  if(b.dataset.op==="toggle")confirmPermit({...editable(l),enabled:!l.enabled});
};
