"use strict";
// Extend the server navigation without forking the four released scripts.
(()=>{
  if(names.length!==8||names[7]!=="运行监控")throw Error("需要重新核对服务器版菜单");
  const oldGo=go,oldRefresh=refresh,oldLogin=showLogin,oldDraw=drawScreens;
  const icons=["M3 4h18v16H3z M6 9h12 M6 15h12 M10 7v4 M15 13v4","M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4","M2 12h5l3-8 4 16 3-8h5"];
  ["屏幕参数测试","发布记录","发布监控"].forEach((name,i)=>{
    names.push(name);paths.push(icons[i]);
    nav.insertAdjacentHTML("beforeend",`<button data-view="${8+i}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="${icons[i]}"/></svg>${name}</button>`);
  });
  nav.append(nav.querySelector('[data-view="7"]'));
  const mode=document.querySelector("header .tag");
  const isolated=!!document.querySelector("script[data-isolated]");
  if(isolated)mode.textContent="本地验证 · 示例数据 · 不连接设备服务商";
  if(isolated)for(const id of ["syncScreens","vendorLogin"]){
    $(id).disabled=true;
    $(id).title="离线验证不连接设备服务商";
  }
  refresh=function(){
    if(view>=8)return Display.refresh(++seq);
    return oldRefresh();
  };
  $("refresh").onclick=refresh;
  go=function(i){
    oldGo(i);
    for(const el of nav.children)el.classList.toggle("on",Number(el.dataset.view)===i);
    Display.leave();
    $("auto").parentElement.hidden=i===8;
    if(i===8)clearInterval(refreshTimer);
    if(isolated)mode.textContent=i===7?"本地验证 · 历史脱敏样本，非实时":i===6?"本地验证 · 导出样本，设备服务商连接已禁用":"本地验证 · 示例数据 · 不连接设备服务商";
  };
  showLogin=function(initial){
    Display.reset();oldLogin(initial);
    if(isolated)$("welcome").textContent=initial?"设置本地验证密码":"本地验证登录";
  };
  const originalClick=$("screenRows").onclick;
  $("screenRows").onclick=e=>{
    originalClick(e);
    if(e.target.closest("[data-bind]")&&$("dest")){
      const text=$("lotForm").querySelector(".muted");
      if(text)text.textContent="总开关和单屏开关均开启后，绑定即推送当前余位，已关闭停车场显示 0。解绑停止后续推送，保留现场画面。";
    }
  };
  const lotName=(d,id)=>id?(id+" · "+(d.lots[id]?.name||"未知停车场")):"未绑定";
  function bindingForm(data,initial="",saved=[]){
    const entries=Object.entries(data.targets);
    const options=Object.entries(data.lots).filter(([,l])=>l.enabled).map(([id])=>
      '<option value="'+attr(id)+'" '+(id===initial?'selected':'')+'>'+esc(lotName(data,id))+'</option>').join("");
    const body=entries.map(([k,t])=>tr('<input type="checkbox" value="'+attr(k)+'" aria-label="选择 '+attr(k)+'">',
      '<b>'+esc(k)+'</b><small>'+esc(t.site||"未登记点位")+'</small>',esc(lotName(data,t.lot)),
      t.sendEnabled?tag("已开启"):tag("已关闭","gray"),'<span data-bind-state></span>')).join("");
    form("批量绑定停车场",'<label>目标停车场<select id="bindLot"><option value="">请选择目标</option>'+options+
      '<option value="!">解除已有绑定</option></select></label>'+
      '<div class="tools"><input id="bindQuery" placeholder="设备编号、原停车场或点位"><button type="button" id="bindAll">全选可用项</button><button type="button" id="bindNone">清空</button><b id="bindCount"></b></div>'+
      '<div id="bindRows">'+table("选择|设备编号 / 点位|原停车场|单屏发送|操作条件",body)+'</div>'+
      '<p class="muted">仅修改绑定。测试占用、等待回执或已是目标状态的设备不可选。解绑不会清除现场画面。</p>',"下一步",async()=>{
        const selected=boxes.filter(b=>b.checked&&!b.disabled).map(b=>b.value);
        if(!selected.length||!$("bindLot").value)throw Error("请选择目标和设备");
        confirmBinding(data,$("bindLot").value,selected);
      });
    panel.className="wide";
    if(initial==="!")$("bindLot").value=initial;
    const boxes=[...$("bindRows").querySelectorAll("input")];
    boxes.forEach(b=>b.checked=saved.includes(b.value));
    function redraw(){
      const dest=$("bindLot").value,q=$("bindQuery").value.trim().toLowerCase();
      let count=0;
      for(const b of boxes){
        const t=data.targets[b.value],row=b.closest("tr");
        row.hidden=!(b.value+" "+t.site+" "+lotName(data,t.lot)).toLowerCase().includes(q);
        const why=t.occupied?t.owner:!dest?"请选择目标":dest==="!"?!t.lot?"未绑定":"":t.lot===dest?"已绑定目标":"";
        b.disabled=row.hidden||!!why;
        if(b.disabled)b.checked=false;
        if(b.checked)count++;
        row.querySelector("[data-bind-state]").textContent=why||(t.offline?"可选 · 当前离线":"可选");
      }
      $("bindCount").textContent="已选 "+count+" 台";
      $("lotForm").querySelector("footer .primary").disabled=!count;
    }
    $("bindLot").onchange=()=>{boxes.forEach(b=>b.checked=false);redraw()};
    $("bindQuery").oninput=$("bindRows").onchange=redraw;
    $("bindAll").onclick=()=>{boxes.forEach(b=>b.checked=!b.disabled);redraw()};
    $("bindNone").onclick=()=>{boxes.forEach(b=>b.checked=false);redraw()};
    redraw();
  }
  function confirmBinding(data,dest,ids){
    const lot=dest==="!"?"":dest;
    const possible=ids.filter(id=>lot&&data.live&&data.targets[id].sendEnabled);
    const rows=ids.map(id=>tr(esc(id),esc(lotName(data,data.targets[id].lot)),esc(lotName(data,lot)),
      possible.includes(id)?tag("可能推送","warn"):lot?"本次不推送":"停止联动")).join("");
    form(lot?"确认批量绑定":"确认批量解绑",
      '<p>共 '+ids.length+' 台　'+tag("总开关"+(data.live?"已开启":"已关闭"),data.live?"warn":"gray")+
      '　可能触发推送 '+possible.length+' 台</p><div id="bindDiff">'+table("设备编号|原停车场|变更后|操作影响",rows)+'</div>'+
      '<p>仅在线、余位有效且满足发送间隔时推送，停车场关闭时发送 0。离线设备恢复后重新检查。解绑保留现场画面。</p>'+
      '<button type="button" class="link" id="bindBack">返回修改</button>',lot?"确认绑定":"确认解绑",async()=>{
        const result=await Display.api("bindings",{epoch:data.epoch,live:data.live,lot,lotVersion:data.lots[lot]?.version||0,
          targets:ids.map(id=>Display.ref(id,data))});
        panel.close();await refresh();notice("已"+(lot?"绑定":"解绑")+" "+result.count+" 台屏幕");
      },!lot);
    panel.className="wide";
    $("bindBack").onclick=()=>bindingForm(data,dest,ids);
  }
  function showLinks(data,id,items){
    const lot=data.lots[id],spaces=!lot.enabled?"接收停用":lot.status==="CLOSED"?"0（已关闭）":lot.status==="OPEN"?lot.spaces:"未知";
    const rows=items.map(([k,t])=>{
      const r=t.lastSuccess;
      return tr('<b>'+esc(k)+'</b><small>'+esc(t.site||"未登记点位")+'</small>',
        t.offline?tag("离线或过期","gray"):tag("在线"),t.sendEnabled?"开启":"关闭",esc(t.owner),
        r?esc(r.digits)+'<small>'+time(r.finished)+(r.lot!==id?" · 原停车场":"")+'</small>':"—",
        esc(t.link)+(Display.limitWarning?.(lot)||""));
    }).join("");
    openPanel("停车场联动 · "+esc(lotName(data,id)),
      '<div class="line"><p>最新余位 <b>'+esc(spaces)+'</b>　绑定 '+items.length+' 台　总开关'+(data.live?"开启":"关闭")+'</p>'+
      '<button id="linkBind" '+(!lot.enabled||data.secondary?"disabled":"")+'>批量绑定停车场</button></div>'+
      '<div id="lotLinks">'+table("屏幕 / 点位|状态|单屏|占用|上次联动成功 / 时间|联动状态",rows).replace("暂无符合条件的事件","暂无绑定屏幕")+'</div>'+
      '<p class="muted">联动成功依据设备服务商回执，手动测试不覆盖成功记录。</p>',true);
    $("linkBind").onclick=()=>bindingForm(data,id);
  }
  let lotSnapshot,linkData;
  const originalList=drawList;
  drawList=function(){
    originalList();
    const tableNode=$("lotRows").querySelector("table");
    if(!tableNode||view!==5)return;
    if(lotSnapshot!==dataSet){
      lotSnapshot=dataSet;
      linkData=Display.inventory();
    }
    linkData.then(data=>{
      if(!tableNode.isConnected||view!==5)return;
      for(const btn of tableNode.querySelectorAll('[data-op="details"]')){
        const id=btn.dataset.id,cell=btn.closest("tr").cells[5];
        if(!Object.hasOwn(data.lots,id))continue;
        const items=Object.entries(data.targets).filter(([,t])=>t.lot===id);
        const last=items.map(([,t])=>t.lastSuccess).filter(r=>r&&r.lot===id).sort((a,b)=>b.id-a.id)[0];
        cell.innerHTML='<button class="link" data-links="'+attr(id)+'">绑定 '+items.length+' 台</button>'+
          '<small>在线 '+items.filter(([,t])=>!t.offline).length+' · 开启 '+items.filter(([,t])=>t.sendEnabled).length+'</small>'+
          '<small>最近成功 '+(last?time(last.finished).slice(5):"—")+'</small>';
        cell.querySelector("button").onclick=()=>showLinks(data,id,items);
      }
    }).catch(e=>{if(tableNode.isConnected)$("error").textContent=e.message});
  };
  $("findLot").oninput=$("permit").onchange=drawList;
  $("resetScreen").insertAdjacentHTML("beforebegin",`
    <select id="screenSend" aria-label="单屏发送开关">
      <option value="">全部发送开关</option><option value="on">单屏发送已开启</option><option value="off">单屏发送已关闭</option>
    </select>
    <select id="screenRecent" aria-label="最近30天离线记录">
      <option value="">近30天离线记录 · 全部</option><option value="yes">近30天有离线记录</option>
      <option value="back">近30天离线后已恢复在线</option><option value="no">近30天无离线记录</option>
    </select>`);
  const clearScreenFilters=()=>{$("screenSend").value=$("screenRecent").value=""};
  const oldReset=resetScreens,clearButton=$("resetScreen").onclick;
  resetScreens=function(){clearScreenFilters();oldReset()};
  $("resetScreen").onclick=()=>{clearScreenFilters();clearButton()};
  $("screenSend").onchange=$("screenRecent").onchange=()=>{page=1;drawScreens()};
  let screenSource,screenRequest,drawId=0;
  const baseRender=renderScreens;
  renderScreens=function(data){
    baseRender(data);
    const hint=document.createElement("section");hint.className="pad";
    hint.classList.add("line","batchBar");
    hint.innerHTML='<div><b>屏幕发送控制</b>　<span id="deviceSummary">正在读取…</span><small>自动推送每屏至少间隔 10 秒，只发送最新余位。手动测试不限间隔。列表筛选不改变批量操作的可选范围。</small></div><div class="tools"><button id="batchBind" disabled>批量绑定停车场</button><button id="batchStyles" disabled>批量设置显示参数</button><button id="batchDevices" class="primary" disabled>批量设置开关</button></div>';
    $("top").append(hint);
  };
  drawScreens=function(){
    if(!inventory)return;
    const serial=seq,token=++drawId,send=$("screenSend").value,recent=$("screenRecent").value;
    const current=()=>serial===seq&&view===6&&token===drawId;
    const include=r=>!recent||(!inventory.unreadable&&(recent==="no"?!r.recentOutage:
      recent==="back"?!!r.recentOutage?.ended&&r.online===true:!!r.recentOutage));
    if(screenSource!==inventory||!screenRequest){
      $("screenRows").textContent="正在读取屏幕与发送状态…";
      screenSource=inventory;
      screenRequest=Promise.all([Display.inventory(),Display.api("templates").catch(()=>null)]);
    }
    screenRequest.then(([data,templates])=>{
      if(!current())return;
      data.templates=templates;
      oldDraw(r=>include(r)&&(!send||data.targets[r.id]?.sendEnabled===(send==="on")));
      const tableNode=$("screenRows").querySelector("table");
      const devices=Object.values(data.targets);
      $("deviceSummary").innerHTML=tag("总开关"+(data.live?"已开启":"已关闭"),data.live?"warn":"gray")+"　单屏开启 "+devices.filter(t=>t.sendEnabled).length+" / "+devices.length;
      $("deviceSummary").insertAdjacentHTML("beforeend","　sandbox 可管理全部屏幕");
      $("batchBind").disabled=data.secondary;
      $("batchBind").onclick=()=>bindingForm(data);
      $("batchStyles").disabled=data.secondary;
      $("batchStyles").onclick=()=>Display.configure(data);
      $("batchDevices").disabled=data.secondary;
      $("batchDevices").onclick=()=>Display.batch(data);
      if(recent&&inventory.unreadable){
        $("screenRows").textContent="离线记录暂不可读，请稍后刷新。";
        return;
      }
      if(!tableNode)return;
      tableNode.querySelector("thead tr").insertCell(1).outerHTML="<th>单屏发送</th>";
      for(const b of document.querySelectorAll("#screenRows [data-edit]")){
        const id=b.dataset.edit,t=data.targets[id];
        if(!t)continue;
        const row=b.closest("tr");
        row.cells[0].innerHTML="<b>"+esc(t.label)+"</b><small>"+tag(t.owner,t.occupied?"warn":"gray")+" "+(t.profile.version?"参数 V"+t.profile.version:"默认参数")+"</small>";
        row.cells[0].insertAdjacentHTML("beforeend","<small>"+Display.versionStatus(t)+"　"+esc(t.link)+"</small>"+(Display.limitWarning?.(data.lots[t.lot])||""));
        row.cells[0].insertAdjacentHTML("beforeend",Display.savedDetails?.(t,data)||"");
        const toggle=row.insertCell(1);
        toggle.innerHTML=Display.deviceButton(id,data);
        Display.wireDevice(toggle.querySelector("[data-toggle-screen]"),data);
        row.cells[0].title=t.label+" · "+t.link;
        row.cells[0].querySelector("b").style.whiteSpace="normal";
        for(const btn of row.querySelectorAll("[data-bind],[data-remove]")){
          btn.disabled=t.occupied;
          btn.title=t.occupied?"请先在参数测试页解除测试占用":"";
        }
        const button=document.createElement("button");
        button.className="link";button.textContent="参数测试";button.dataset.display=b.dataset.edit;
        button.onclick=e=>{e.stopPropagation();Display.select(b.dataset.edit)};
        b.before(button);
      }
    }).catch(e=>{
      if(!current())return;
      screenRequest=null;
      if(send)$("screenRows").textContent="单屏发送状态暂不可读，请稍后刷新。";
      else oldDraw(include);
      $("error").textContent=e.message;
    });
  };
})();
