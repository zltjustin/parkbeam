"use strict";
const Display=(()=>{
  const root="/demo/panels/";
  const results={cancelled:"开关变化，已取消提交",failed:"执行失败",success:"执行成功",offline:"离线失败",waiting:"等待回执",timeout:"回执超时",unknown:"响应丢失",late:"忽略迟到回执",invalid:"回执格式异常"};
  const origins={test:"手动试验",auto:"余位联动",restore:"恢复画面"};
  const labels={digits:"数字",size:"字号",bold:"加粗",font:"字体",color:"文字颜色",kind:"播放项",channels:"屏彩类型",width:"画布宽度",height:"画布高度",w:"区宽",h:"区高",x:"起点 X",y:"起点 Y",generation:"协议",mode:"发送方式",program:"节目号",region:"分区号",pad:"补位",decoder:"解码",horizontal:"水平对齐",vertical:"垂直对齐"};
  const choices={color:{65280:"绿色",255:"红色",65535:"黄色",16711680:"蓝色",16711935:"紫色",16776960:"青色",16777215:"白色"},channels:{1:"单基色",2:"双基色",3:"三基色"},kind:{raster:"图片字幕",text:"普通文本"},generation:{GEN_B:"示例 B",GEN_A:"示例 A"},mode:{program:"完整节目",refresh:"实时刷新"},horizontal:{left:"居左",center:"居中",right:"居右"},vertical:{top:"顶部",center:"居中",bottom:"底部"},decoder:{server:"服务器",card:"控制卡"},font:Object.fromEntries(["微软雅黑","宋体","黑体","楷体","幼圆","隶书","华文琥珀"].map(n=>[n,n]))};
  const titleFor=(k,v)=>choices[k]?.[v]??(typeof v==="boolean"?(v?"是":"否"):v);
  const opts=(o,v)=>Object.entries(o).map(([k,n])=>`<option value="${attr(k)}" ${String(v)===k?"selected":""}>${esc(n)}</option>`).join("");
  async function api(url,body){
    const res=body?await post(root+url,body):await fetch(root+url,{signal:AbortSignal.timeout(7000)});
    if(res.status===401){showLogin(false);throw Error("登录已过期")}
    const data=await res.json();
    if(!res.ok){
      const msg=Array.isArray(data.detail)?data.detail[0].msg:data.detail;
      throw Error(String(msg||"操作失败").replace("Value error, ",""));
    }
    return data;
  }
  function field(k){
    const v=draft.style[k],id="lab_"+k,list=choices[k];
    const input=list?`<select id="${id}">${opts(list,v)}</select>`:typeof v==="boolean"?`<input type="checkbox" id="${id}" ${v?"checked":""}>`:`<input type="number" id="${id}" step="1" value="${attr(v??"")}">`;
    return `<label>${labels[k]}${input}</label>`;
  }
  const fields=str=>str.split(" ").map(field).join("");
let state,key="",draft,log,criteria={},scale=8,grid=true,advanced=false,info="",busy=false;
  const first=8,inventory=()=>api("state");
  const target=()=>state.targets[key];
  const profile=()=>target().profile;
  const ref=(id,data=state)=>({screen:id,binding:data.targets[id].binding,revision:data.targets[id].profile.revision});
  const nameList=()=>Object.fromEntries(Object.entries(state.targets).map(([id,t])=>[id,t.label]));
  const displayName=r=>/^\d+$/.test(r.screen)?r.screen+(state.lots[r.lot]?" · "+state.lots[r.lot].name:""):"历史样本 "+r.screen;
  const status=r=>tag(results[r.result]||"待核实",r.result==="success"?"":"warn");
  const value=n=>n==null?"—":esc(n);
  function limitWarning(lot){
    if(!lot||typeof overCapacity!=="function"||!overCapacity(lot.status,lot.spaces,lot.capacity))return "";
    return '<small data-over-limit style="color:#b42318;white-space:normal;font-weight:600">余位超限 '+lot.spaces+' / '+lot.capacity+'，已暂停自动推送</small>';
  }
  const spaces=lot=>!lot?"—":!lot.enabled?"接收已停用":lot.status==="CLOSED"?"0（已关闭）":lot.status==="OPEN"?value(lot.spaces):"未知，暂停推送";
  const defaults=()=>({...state.defaults});
  function select(id){key=id;draft=null;info="";go(first)}
  let monitorFilter={};
  function leave(){if(view!==9)criteria={};if(view!==10)monitorFilter={}}
  function reset(){state=log=draft=null;key=info="";criteria={};monitorFilter={}}
  function loadStyle(style){
    draft={digits:draft?.digits??"99",style:{...style}};
    render();
  }
  async function load(ticket){
    try{
      const data=await inventory();
      if(view===8)data.templates=await api("templates");
      if(view===10)data.templates=await api("templates").catch(()=>null);
      if(ticket!==seq)return;
      state=data;
      if(!target()){
        key=Object.keys(state.targets).sort()[0];draft=null;
      }
      $("stamp").textContent="更新时间 "+time(state.at).slice(11);
      $("stamp").className="";$("error").textContent="";
      if(view===8){
        if(!key){$("content").textContent="请先登记设备";return}
        if(!draft)draft={digits:"99",style:{...(profile().template||defaults())}};
        render();
      }else if(view===9){
        const q={...criteria,page};delete q.from;delete q.until;
        const data=await api("records?"+new URLSearchParams(q));
        if(ticket!==seq)return;
        log=data;records();
      }else monitor();
    }catch(e){if(ticket===seq)$("error").textContent=e.message}
  }
  function matches(style,templates){
    if(!style)return [];
    const keys=Object.keys(style);
    return templates.filter(t=>Object.keys(t.style).length===keys.length&&keys.every(k=>style[k]===t.style[k]));
  }
  function matchedName(style,templates){
    if(!style)return "现场默认参数";
    if(!templates)return "模板读取失败";
    return matches(style,templates).map(t=>t.name).join("、")||"自定义参数";
  }
  function savedDetails(t,data){
    const s=t.profile.template||data.defaults;
    const lines=Object.entries(s).map(([k,v])=>esc(labels[k]||k)+"　"+esc(String(titleFor(k,v)))).join("<br>");
    return '<details data-saved-style style="white-space:normal;overflow-wrap:anywhere;max-width:260px"><summary style="cursor:pointer;color:#116198">'+
      esc(matchedName(t.profile.template,data.templates))+' · 参数详情</summary><small>'+lines+'</small></details>';
  }
  const version=v=>v?"V"+v:"默认";
  const last=r=>r?'<b class="num">'+value(r.digits)+'</b>　'+status(r)+'<small>'+time(r.finished||r.at)+'</small>':"—";
  function versionStatus(t){
    const v=t.profile.version,a=t.lastAuto,s=t.lastSuccess;
    if(t.applying)return tag("发布排队中","warn");
    if(a&&a.version===v&&!a.finished)return tag("等待确认","warn");
    if(a&&a.version===v&&a.result!=="success")return tag("发布异常","bad");
    if(!s)return tag("尚未发布","gray");
    return s.version===v?tag("已应用"):tag("待应用","warn");
  }
  function manage(data,only,scope){
    const list=only?[only]:(scope??Object.keys(data.targets));
    const rows=list.map(id=>{
      const t=data.targets[id];
      return tr('<input type="checkbox" value="'+id+'" aria-label="选择 '+id+'">',
        '<b>'+esc(t.label)+'</b><small>'+esc(t.site||"未登记点位")+'</small>',
        version(t.profile.version)+"　"+versionStatus(t)+savedDetails(t,data),
        spaces(data.lots[t.lot])+limitWarning(data.lots[t.lot]),
        '<span data-why></span>');
    }).join("");
    form(only?"重新发布当前余位":"批量重新发布",
      '<p>使用已保存参数和发送时最新有效余位。不会发送编辑区的测试数字。遵守 示例发布间隔，排队超过 2 分钟自动失效。</p>'+
      (!data.connected?'<p class="muted">此入口未连接发送服务，不能下发现场指令。</p>':'')+
      '<div class="tools"><input id="screenQuery" placeholder="设备编号、停车场或点位"><button type="button" id="selectReady">全选可用项</button><button type="button" id="clearReady">清空</button><b id="chosenCount"></b></div>'+
      '<div id="screenChoices">'+table("选择|设备 / 停车场|保存版本|当前余位|操作条件",rows)+'</div>',
      "确认重新发布",async()=>{
        const ids=boxes.filter(b=>b.checked&&!b.disabled).map(b=>b.value);
        if(!ids.length)throw Error("请先选择符合条件的设备");
        if(!confirm("确认申请现场发布"+" · "+ids.length+" 台\n"+ids.map(id=>data.targets[id].label).join("\n")))return;
        const result=await api("apply",{targets:ids.map(id=>ref(id,data)),epoch:data.epoch});
        panel.close();await refresh();
        notice(result.count+" 台已加入发布队列，请在发布监控核对回执");
      });
    panel.className="wide";
    const boxes=[...$("screenChoices").querySelectorAll("input")];
    function count(){
      const n=boxes.filter(b=>b.checked).length;
      $("chosenCount").textContent="已选 "+n+" 台";
      $("lotForm").querySelector("footer .primary").disabled=!n;
    }
    function redraw(){
      for(const b of boxes){
        const t=data.targets[b.value],row=b.closest("tr");
        row.hidden=!(t.label+" "+t.site).toLowerCase().includes($("screenQuery").value.trim().toLowerCase());
        const why=t.canApply?"":!data.connected?"发送服务未连接":!t.profile.template?"未保存参数":t.applying?"已排队":t.link;
        b.disabled=!!why||row.hidden;
        if(b.disabled)b.checked=false;
        if(only&&!b.disabled)b.checked=true;
        row.querySelector("[data-why]").textContent=why||"可操作";
      }
      count();
    }
    $("screenChoices").onchange=count;
    $("screenQuery").oninput=redraw;
    $("selectReady").onclick=()=>{boxes.forEach(b=>b.checked=!b.disabled);count()};
    $("clearReady").onclick=()=>{boxes.forEach(b=>b.checked=false);count()};
    redraw();
  }
  function deviceButton(id,data){
    const t=data.targets[id],on=t.sendEnabled;
    return '<button type="button" class="screenToggle" role="switch" aria-checked="'+!!on+'" aria-label="'+attr(t.label)+' 发送开关" data-toggle-screen="'+id+'" '+(data.secondary?"disabled":"")+'><i></i>'+(on?"已开启":"已关闭")+'</button>';
  }
  async function setDevices(ids,enabled,data){
    if(!ids.length)throw Error("请选择设备");
    const affected=ids.filter(id=>data.targets[id].sendEnabled!==enabled);
    if(!affected.length)throw Error("所选设备已是目标状态");
    const labels=affected.map(id=>data.targets[id].label);
    const warning=enabled?(data.live?"总开关已开启，获准的绑定设备可能立即推送。":"当前总开关关闭，仅保存单屏设置。"):"停止新的手动及自动发送，不撤回在途任务。";
    if(!confirm("确认"+(enabled?"开启":"关闭")+" "+affected.length+" 块屏幕的发送开关？\n"+warning+"\n"+labels.slice(0,8).join("\n")+(labels.length>8?"\n… 共 "+labels.length+" 块":"")))return;
    const response=await api("devices",{enabled,targets:affected.map(id=>ref(id,data))});
    if(panel.open)panel.close();
    await refresh();
    notice("已"+(enabled?"开启":"关闭")+" "+response.count+" 块屏幕的发送开关");
  }
  function wireDevice(node,data){
    const id=node.dataset.toggleScreen;
    node.onclick=async e=>{
      e.stopPropagation();node.disabled=true;
      try{await setDevices([id],!data.targets[id].sendEnabled,data)}
      catch(error){$("error").textContent=error.message}
      finally{node.disabled=false}
    };
  }
  function batch(data){
    const rows=Object.entries(data.targets).map(([id,t])=>tr(
      '<input type="checkbox" aria-label="选择 '+id+'" value="'+id+'">',esc(t.label),esc(t.site||"—"),
      tag(t.sendEnabled?"已开启":"已关闭",t.sendEnabled?"":"gray"),esc(t.link)+limitWarning(data.lots[t.lot]))).join("");
    form("批量设置发送开关",`<p>仅修改选中的单屏开关，保留绑定、测试占用和显示参数。</p>
      <div class="tools"><input id="batchFilter" placeholder="设备编号、停车场或点位" aria-label="搜索设备"><button id="batchAll" type="button">全选筛选结果</button><button id="batchClear" type="button">清空</button></div>
      <div id="batchRows">${table("选择|设备 / 停车场|安装点位|单屏开关|联动",rows)}</div>
      <div class="line"><b id="batchCount"></b><select id="batchMode" aria-label="操作"><option value="off">批量关闭</option><option value="on">批量开启</option></select></div>`,"下一步",async()=>{
        await setDevices(boxes.filter(b=>b.checked).map(b=>b.value),$("batchMode").value==="on",data);
      });
    panel.className="wide";
    const boxes=[...$("batchRows").querySelectorAll("input")];
    const update=()=>{
      const count=boxes.filter(b=>b.checked).length;
      $("batchCount").textContent="已选 "+count+" / "+boxes.length+" 块";
      $("lotForm").querySelector("footer .primary").disabled=!count;
    };
    $("batchRows").onchange=update;
    $("batchFilter").oninput=e=>{
      for(const b of boxes){
        const t=data.targets[b.value],row=b.closest("tr");
        row.hidden=!(t.label+" "+t.site).toLowerCase().includes(e.target.value.trim().toLowerCase());
        if(row.hidden)b.checked=false;
      }
      update();
    };
    $("batchAll").onclick=()=>{boxes.forEach(b=>b.checked=!b.closest("tr").hidden);update()};
    $("batchClear").onclick=()=>{boxes.forEach(b=>b.checked=false);update()};
    update();
  }
  function templateTools(templates){
    const list=$("templateList");
    list.replaceChildren(new Option("选择参数来源",""),new Option("系统默认参数","default"),new Option("本屏已保存参数","saved"));
    list.options[2].disabled=!profile().template;
    const counts=new Map(templates.map(t=>[t.id,0]));
    for(const target of Object.values(state.targets)){
      for(const row of matches(target.profile.template,templates))counts.set(row.id,counts.get(row.id)+1);
    }
    for(const row of templates)list.add(new Option(row.name+" · 匹配 "+counts.get(row.id)+" 块"+(row.tested?" · 已测试":""),row.id));
    const selected=()=>templates.find(t=>String(t.id)===list.value);
    list.onchange=()=>{
      const t=selected(),s=t?.style||(list.value==="default"?defaults():list.value==="saved"?profile().template:null);
      $("usePreset").disabled=!s;
      $("removePreset").hidden=!t;
      $("templateInfo").textContent=s?(t?"匹配 "+counts.get(t.id)+" 块 · ":"")+s.width+"×"+s.height+" · "+s.font+" "+s.size+" 点 · "+titleFor("color",s.color):"载入只替换编辑区参数，不会保存或发送。批量配置请到屏幕管理。";
    };
    list.onchange();
    $("usePreset").onclick=()=>{
      const t=selected(),s=t?.style||(list.value==="default"?defaults():profile().template);
      if(!s)return;
      info="已载入 "+(t?.name||list.selectedOptions[0].text)+"，仅修改编辑区";
      const id=list.value;
      loadStyle(s);
      $("templateList").value=id;$("templateList").onchange();
    };
    $("removePreset").onclick=async()=>{
      const t=selected();
      if(!confirm("删除模板「"+t.name+"」？已保存的设备参数不受影响。"))return;
      try{await api("templates/remove",{id:t.id});await refresh()}catch(e){$("error").textContent=e.message}
    };
    $("savePreset").onclick=()=>{
      const style={...draft.style};
      form("将当前参数存为模板",`<p>${style.width}×${style.height} · ${style.font} ${style.size} 点 · ${titleFor("color",style.color)}</p>
        <label>模板名称<input id="presetName" maxlength="40" required placeholder="例如　48×32 绿色居中"></label>
        <p><label><input id="testedPreset" type="checkbox"> 我已测试并确认这组显示参数</label></p>
        <small>测试标记由操作员确认。模板不包含设备编号、测试数字、开关或停车场绑定。</small>`,"保存模板",async()=>{
        const result=await api("templates",{name:$("presetName").value.trim(),style,tested:$("testedPreset").checked});
        panel.close();await refresh();
        if($("templateList")){$("templateList").value=String(result.id);$("templateList").onchange()}
        notice("已保存参数模板");
      });
    };
  }
  function control(){
    const box=document.createElement("section");
    box.className="labBox";
    const list=Object.values(state.targets).filter(t=>t.sendEnabled&&t.lot);
    box.innerHTML='<div class="line"><b>模拟发布总开关　'+tag(state.live?"已开启":"已关闭",state.live?"warn":"gray")+'</b><button id="masterSwitch" '+(state.secondary||!state.ready&&!state.live?"disabled":"")+'>'+(state.live?"关闭模拟发布":"开启模拟发布")+'</button></div>'+
      '<small>'+(state.secondary?"总开关与手动实发请使用 HTTPS 管理入口。本页共享绑定、占用和余位推送状态。":state.ready?"总开关状态在服务重启后保留。开启时校验设备服务商登录。同步控制手动和自动推送。已绑定且单屏开启 "+list.length+" 块，关闭停车场显示 0，未知状态不发。":"发送服务未连接或暂无设备，不能实发。")+'</small>'+
      (state.fault?'<p class="off">'+esc(state.fault)+'</p>':"");
    $("top").prepend(box);
    $("masterSwitch").onclick=async e=>{
      const enabled=!state.live;
      if(enabled&&!confirm("开启后将立即检查并推送单屏开关已开启的绑定屏的最新余位。关闭停车场显示 0。\n"+list.map(t=>t.label).join("\n")+"\n确认允许模拟发布？"))return;
      e.target.disabled=true;
      try{await api("switch",{enabled,epoch:state.epoch});await refresh()}
      catch(err){$("error").textContent=err.message;e.target.disabled=false}
    };
  }
  function jsonViewer(box,raw){
    const pretty=JSON.stringify(JSON.parse(raw),null,2);
    box.insertAdjacentHTML("beforeend",'<pre tabindex="0" aria-label="JSON 数据"></pre>'+
      '<div class="tools"><button type="button" data-raw>查看原文</button><button type="button" data-copy-json>复制 JSON</button><small role="status"></small></div>');
    const pre=box.querySelector("pre"),toggle=box.querySelector("[data-raw]"),msg=box.querySelector('[role="status"]');
    let compact=false;
    pre.textContent=pretty;
    toggle.onclick=()=>{
      compact=!compact;pre.textContent=compact?raw:pretty;
      toggle.textContent=compact?"格式化":"查看原文";
    };
    box.querySelector("[data-copy-json]").onclick=async()=>{
      try{await navigator.clipboard.writeText(raw);msg.textContent="已复制"}
      catch{
        if(!compact)toggle.click();
        const range=document.createRange();range.selectNodeContents(pre);
        const sel=window.getSelection();sel.removeAllRanges();sel.addRange(range);
        msg.textContent="已选中，请手动复制";
      }
    };
  }
  function showRequest(box,req,row){
    if(!row){
      box.innerHTML='<div class="line"><b>renderData · '+esc(req.type)+'</b>'+tag("参数预览 · 未发送","warn")+'</div>';
      jsonViewer(box,req.renderData);
      return;
    }
    const c=row.config,duration=row.finished?Math.max(0,Date.parse(row.finished)-Date.parse(row.at))+" ms":"—";
    box.innerHTML='<div class="line"><b>任务 #'+row.id+"　"+esc(row.screen)+'</b>'+status(row)+'</div>'+
      '<div class="traceMeta"><span>测试数字<b>'+value(row.digits)+'</b></span><span>设备服务商任务号<b>'+value(row.sno)+'</b></span><span>总耗时<b>'+duration+'</b></span></div>'+
      '<small>提交 '+time(row.at)+'　完成 '+time(row.finished)+'</small>';
    function part(label,path,meta,raw,empty,open){
      const section=document.createElement("details");
      section.open=open;
      section.innerHTML='<summary>'+label+'<small>'+esc(meta)+'</small></summary><small>LOCAL demo/'+path+'</small>';
      if(raw)jsonViewer(section,raw);
      else section.insertAdjacentHTML("beforeend",'<p class="muted">'+esc(empty)+'</p>');
      box.append(section);
    }
    part("发送参数 JSON","send",req?"请求已写出 · "+req.type+" · "+(req.ts?.length===13?"毫秒":"秒")+" · renderData"+(c.legacy||c.protocol==="local-render"?" · 示例渲染":""):"无原文",req?.renderData,"未完成写出或历史任务未记录。",false);
    const reply=(title,path,r,empty,prefix="")=>{
      const meta=r?[prefix,time(r.at),r.http?"HTTP "+r.http:"未取得 HTTP 状态",r.ms+" ms",r.filtered?"部分字段受保护":"",r.error].filter(Boolean).join(" · "):empty;
      part(title,path,meta,r?.body,r?.error||empty,!!r);
    };
    reply("设备服务商接口响应","send",c.response,"暂无响应记录");
    reply("设备服务商执行回执","state",c.receipt,!row.finished?"等待设备服务商回执":"暂无回执记录",c.queries?"第 "+c.queries+" 次查询":"");
  }
  async function requestPanel(t){
    const box=$("lastRequest"),id=key,last=t.lastTest;
    const preview=$("previewRequest");
    if(preview)preview.onclick=async()=>{
      const args={...ref(id),digits:draft.digits,style:{...draft.style}};
      const sample=$("requestSample");
      sample.hidden=false;sample.textContent="正在生成…";
      try{
        const data=await api("request-preview",args);
        if(sample.isConnected&&!sample.hidden)showRequest(sample,data,null);
      }catch(e){sample.textContent=e.message}
    };
    if(!last){box.textContent="暂无手动发送记录。";return}
    box.textContent="正在读取任务 #"+last.id+"…";
    try{
      const r=(await api("records?origin=test&screen="+encodeURIComponent(id)+"&task="+last.id)).rows[0];
      if(!box.isConnected)return;
      if(r?.id===last.id&&r.screen===id){
        showRequest(box,r.config.request,r);
        if(r.finished&&$("labResult").textContent.startsWith("设备服务商已受理"))$("labResult").textContent="任务 #"+r.id+" · "+(results[r.result]||"请核查");
        if(r.finished&&t.profile.pending===r.id){await refresh();return}
        if(!r.finished){
          const watch=async()=>{
            if(!box.isConnected||view!==8||key!==id)return;
            try{
              const updated=(await api("records?origin=test&screen="+encodeURIComponent(id)+"&task="+last.id)).rows[0];
              if(!updated||!box.isConnected||key!==id||view!==8)return;
              const expanded=[...box.querySelectorAll("details")].map(d=>d.open);
              showRequest(box,updated.config.request,updated);
              box.querySelectorAll("details").forEach((d,i)=>{if(i===0||r.config.receipt||i===1)d.open=expanded[i]});
              if(!updated.finished)setTimeout(watch,5000);
              else{
                info="任务 #"+updated.id+" · "+(results[updated.result]||"请核查");
                await refresh();
              }
            }catch{if(box.isConnected)$("error").textContent="回执读取失败，请刷新页面"}
          };
          setTimeout(watch,5000);
        }
      }
      else box.textContent="任务 #"+last.id+" 没有已写出的请求原文。";
    }catch(e){box.textContent="请求原文读取失败，请刷新重试。"}
  }
  async function sendField(){
    if(busy)return;
    const id=key,item={...ref(id),digits:draft.digits,style:{...draft.style}},s=item.style;
    busy=true;
    try{
      const r=await api("prepare",item);
      if(view!==8||key!==id)return;
      const mode=s.mode==="program"?"覆盖完整节目":"刷新分区 "+s.region;
      const protocol="离线渲染示例"+(s.kind==="raster"?" / "+titleFor("decoder",s.decoder)+"解码":"");
      if(!confirm(protocol+"\n模拟发布至 "+r.label+" "+r.site+"\n"+mode+" · 节目 "+s.program+" · 数字 "+item.digits+"\n"+s.width+"×"+s.height+" · "+s.size+" 点 · "+titleFor("color",s.color)+"\n确认已核对设备及恢复方案，发送一次？"))return;
      const result=await api("send",{screen:id,ticket:r.ticket});
      if(view!==8||key!==id)return;
      info=result.result==="cancelled"?"开关状态变化，本次未发送":result.sno?"设备服务商已受理 "+result.sno+"，请在下方核对回执":result.result==="failed"?"设备服务商拒绝了本次提交，请查看调试信息":"提交结果未知，记录已保留，请核实现场画面";
      await refresh();
    }catch(err){$("error").textContent=err.message}
    finally{busy=false}
  }
  function render(){
    const t=target(),p=profile(),s=draft.style;
    const owner=p.pending?"有未决回执，锁定中":p.hold?`${p.heldBy||"sandbox"} · ${p.heldAt?time(p.heldAt):"历史测试"}开始占用`:"无测试占用";
    $("top").innerHTML=`<div class="labTarget"><b>屏幕设备</b><select id="labTarget" aria-label="屏幕设备">${opts(nameList(),key)}</select>
      <small>档案 ${esc(t.spec)}　${p.version?"已保存 v"+p.version:"使用现场验证默认值"}</small>${tag(t.offline?"离线或状态过期":"在线",t.offline?"warn":"gray")}</div>
      <section class="labBox"><div class="line"><div>${tag(t.owner,t.occupied?"warn":"")}　${esc(owner)}　${esc(t.link)}${limitWarning(state.lots[t.lot])}</div>
      <div class="tools">单屏发送 ${deviceButton(key,state)}<button id="fieldLock" ${p.pending?"disabled":""}>${p.hold?"结束测试并释放":"申请测试占用"}</button></div></div>
      <small>自动推送最短间隔 10 秒，手动测试不限间隔。测试占用期间暂停联动，结束后请手动释放。</small></section>`;
    $("content").innerHTML=`<div class="labCols">
      <section class="labBox"><div class="line labTitle"><h2>显示参数</h2><button id="savePreset" class="link">＋ 存为模板</button></div>
        <div class="presetBlock"><b>参数来源</b>
          <div class="tools"><select id="templateList" aria-label="参数来源"></select><button id="usePreset">载入参数</button><button id="removePreset" class="link off">删除模板</button></div>
          <small id="savedMatch">本屏保存　${esc(matchedName(p.template,state.templates))}</small><small id="draftMatch"></small><small id="templateInfo"></small></div>
        <div id="labInputs"><div class="labGrid">
          <label>测试数字<input id="labDigits" class="labInput" maxlength="10" inputmode="numeric" value="${attr(draft.digits)}"></label>
          ${fields("kind width height font size color channels horizontal vertical bold")}</div>
        <details id="advancedLab" ${advanced?"open":""}><summary>分区与高级参数</summary>
          <div class="labGrid quad">${fields("x y w h")}</div>
          <button class="link" id="coverLab">分区铺满画布</button>
          <div class="labGrid">${fields("generation mode program region decoder pad")}</div>
          <small>统一使用现场验证协议。示例 A文本按左上定位。</small>
        </details></div>
        <div class="labDiff">现场默认参数为 48×32、三基色、绿色、微软雅黑 25 点加粗。异规格屏幕请先核对尺寸。</div>
        <div class="labAct"><button id="saveStyle" class="primary">保存本屏参数</button><small>保存不发送，后续联动使用本屏已保存参数。</small></div></section>
      <div><section class="labBox"><div class="line labTitle"><h2>点阵预览</h2>
        <div class="tools"><label><input type="checkbox" id="ledGrid" ${grid?"checked":""}>网格</label>
        <select id="ledScale" aria-label="预览倍率">${opts({4:"4 倍",8:"8 倍",12:"12 倍"},scale)}</select></div></div>
        <div class="labCenter"><canvas id="ledCanvas" role="img" aria-label="虚拟点阵屏"></canvas></div>
        <div id="labRead" class="labRead"></div>
        <p class="dim">本机字体近似渲染，虚线为分区。现场测试发送编辑区数字，不会自动保存参数。</p>
        <div class="labAct"><button id="sendField" class="primary" disabled>发送到现场屏幕</button></div>
        <p id="labResult" role="status">${esc(info)}</p></section>
      <section class="labBox requestBox"><div class="line"><h2>现场通信调试信息</h2>
        ${document.querySelector("script[data-isolated]")?'<button type="button" id="previewRequest">预览当前 JSON</button>':""}</div>
        <small>本屏最近一次手动发送 · 仅保留业务字段，隐藏认证信息。受理不代表执行成功。</small>
        <div id="requestSample" hidden></div><div id="lastRequest" aria-live="polite"></div></section>
      </div></div>`;
    control();
    templateTools(state.templates);
    wireDevice($("top").querySelector("[data-toggle-screen]"),state);
    requestPanel(t);
    $("sendField").onclick=sendField;
    $("labTarget").onchange=e=>select(e.target.value);
    $("advancedLab").ontoggle=e=>advanced=e.target.open;
    $("ledGrid").onchange=e=>{grid=e.target.checked;paint()};
    $("ledScale").onchange=e=>{scale=+e.target.value;paint()};
    $("fieldLock").onclick=()=>save(p.hold?"release":"reserve");
    $("saveStyle").onclick=()=>save("save");
    $("coverLab").onclick=()=>{Object.assign(s,{x:0,y:0,w:s.width,h:s.height});render()};
    $("labInputs").oninput=e=>{
      $("requestSample").hidden=true;
      const el=e.target;
      if(el.id==="labDigits")draft.digits=el.value;
      else if(el.id.startsWith("lab_")){
        const k=el.id.slice(4),v=el.value;
        const full=!s.x&&!s.y&&s.width===s.w&&s.height===s.h;
        s[k]=typeof state.defaults[k]==="boolean"?el.checked:typeof state.defaults[k]==="number"?(v===""?null:+v):v;
        if(full&&["width","height"].includes(k)){
          s.w=s.width;s.h=s.height;$("lab_w").value=s.w;$("lab_h").value=s.h;
        }
      }
      $("labResult").textContent="";normalize();paint();
    };
    normalize();paint();
  }
  function normalize(){
    const s=draft.style,four=s.generation==="GEN_A"&&s.mode==="refresh";
    function set(k,v,disabled){
      const el=$("lab_"+k);
      el.disabled=disabled;
      if(!disabled)return;
      s[k]=v;
      if(typeof v==="boolean")el.checked=v;else el.value=v;
    }
    set("kind","text",four);
    const text=s.kind==="text";
    set("font","微软雅黑",text);set("bold",false,text);set("decoder","server",text);
    set("horizontal","left",text&&s.generation==="GEN_A");
    set("vertical","top",text&&s.generation==="GEN_A");
    set("pad",false,!four);
  }
  function paint(){
    const s=draft.style,canvas=$("ledCanvas"),box=$("labRead"),num=draft.digits;

    $("draftMatch").textContent="当前编辑　"+matchedName(s,state.templates);
    const fail=msg=>{box.className="labRead fail";box.textContent=msg;for(const id of ["saveStyle","savePreset"])$(id).disabled=true};
    $("sendField").disabled=true;
    canvas.width=canvas.height=1;
    const ranges={width:[8,256],height:[8,128],size:[8,96],w:[1,256],h:[1,128],x:[0,255],y:[0,127],program:[1,255],region:[1,255]};
    for(const [k,[min,max]] of Object.entries(ranges)){
      if(!Number.isInteger(s[k])||s[k]<min||s[k]>max)return fail(`${labels[k]} 请输入 ${min}～${max} 的整数`);
    }
    if(!/^(0|[1-9][0-9]{0,9})$/.test(num))return fail("请输入 0 或不带前导零的非负整数");
    if(s.x+s.w>s.width||s.y+s.h>s.height)return fail("分区超出画布，请在高级参数中调整");
    if(s.kind==="text"&&![16,24,32].includes(s.size))return fail("普通文本字号可选 16、24、32");
    const cell=s.kind==="text"?s.size/2:Math.ceil(s.size*.6)+Number(s.bold);
    const width=cell*num.length;
    if(width>s.w||s.size>s.h)return fail(`需要 ${width} × ${s.size} 点，超过 ${s.w} × ${s.h} 分区，请缩小字号`);
    $("sendField").disabled=!state.ready||!state.live||target().offline||!profile().hold||!!profile().pending||!target().sendEnabled;
    drawPixels(canvas,s,num,scale,grid);
    box.className="labRead";
    box.textContent=`${s.width} × ${s.height} 点　·　预计占用 ${width} × ${s.size}　·　输入 ${num} → 显示 ${num}`+(s.pad?`　补 ${Math.floor((s.w-width)/cell)} 位空格`:"");
    for(const id of ["saveStyle","savePreset"])$(id).disabled=!!profile().pending;
  }
  function drawPixels(canvas,s,num,scale,grid){
    const cell=s.kind==="text"?s.size/2:Math.ceil(s.size*.6)+Number(s.bold);
    const width=cell*num.length;
    const src=document.createElement("canvas");
    src.width=s.width;src.height=s.height;
    const g=src.getContext("2d");
    const x=s.x+Math.floor((s.w-width)*({left:0,center:.5,right:1})[s.horizontal]);
    const y=s.y+Math.floor((s.h-s.size)*({top:0,center:.5,bottom:1})[s.vertical]);
    g.font=`${s.bold?"bold ":""}${s.size}px "${s.kind==="text"?"Consolas":s.font}",monospace`;
    g.fillStyle="#fff";g.textAlign="center";g.textBaseline="alphabetic";
    g.beginPath();g.rect(s.x,s.y,s.w,s.h);g.clip();
    const metrics=g.measureText("8");
    const base=y+(s.size+metrics.actualBoundingBoxAscent-metrics.actualBoundingBoxDescent)/2;
    [...num].forEach((n,i)=>g.fillText(n,x+(i+.5)*cell,base,cell));
    const pixels=g.getImageData(0,0,s.width,s.height).data;
    canvas.width=s.width*scale;canvas.height=s.height*scale;
    const ctx=canvas.getContext("2d");
    ctx.fillStyle="#04090d";ctx.fillRect(0,0,canvas.width,canvas.height);
    const rgb=[s.color&255,(s.color>>8)&255,(s.color>>16)&255];
    for(let j=0;j<s.height;j++)for(let i=0;i<s.width;i++){
      const a=pixels[(j*s.width+i)*4+3]/255;
      ctx.fillStyle=a?`rgba(${rgb.join(",")},${a})`:"#14232f";
      if(grid){ctx.beginPath();ctx.arc((i+.5)*scale,(j+.5)*scale,scale*.41,0,Math.PI*2);ctx.fill()}
      else ctx.fillRect(i*scale,j*scale,scale,scale);
    }
    ctx.strokeStyle="#77bdff";ctx.setLineDash([4,4]);ctx.strokeRect(s.x*scale+.5,s.y*scale+.5,s.w*scale-1,s.h*scale-1);
    canvas.setAttribute("aria-label","虚拟显示 "+num);
  }
  async function save(action){
    if(busy)return;
    const lock=["release","reserve"].includes(action),t=target(),ticket=seq;
    if(lock&&!confirm(t.label+"　"+(action==="release"?"结束测试并释放本屏？已绑定设备将按总开关恢复最新余位推送。未绑定设备需另行恢复现场画面。":"独占该屏并暂停自动推送，保护其绑定和参数，直至手动释放。继续？")))return;
    busy=true;
    try{
      await api((lock?"lock/":"settings/")+action,lock?ref(key):{...ref(key),digits:draft.digits,style:draft.style});
      if(ticket!==seq)return;
      info={release:"已释放，按当前总开关恢复联动",reserve:"已获得测试占用",save:"本屏参数已保存"}[action];
      await refresh();
    }catch(e){if(ticket===seq)$("labResult").textContent=e.message}
    finally{busy=false}
  }
  function configure(data){
    const ids=Object.keys(data.targets).sort(),templates=data.templates||[];
    const list=ids.filter(id=>data.targets[id].profile.template);
    const rows=ids.map(id=>{
      const t=data.targets[id];
      return tr('<input type="checkbox" aria-label="选择 '+id+'" value="'+id+'">',
        '<b>'+esc(t.label)+'</b><small>'+esc(t.site||"未登记点位")+'</small>',
        esc(t.spec),esc(matchedName(t.profile.template,data.templates))+'<small>'+version(t.profile.version)+'</small>',
        '<span data-fit></span>','<span data-ready></span>');
    }).join("");
    form("批量设置显示参数",`
      <div class="tools"><label>参数来源<select id="styleKind">
        <option value="preset" ${templates.length?"":"disabled"}>已保存模板</option>
        <option value="screen" ${list.length?"":"disabled"}>已有屏幕</option>
        <option value="default">系统默认参数</option></select></label>
        <label id="sourceLabel">选择来源<select id="styleSource" style="max-width:min(320px,72vw)"></select></label>
      </div>
      <div class="presetBlock" id="styleSummary"></div>
      <div class="tools"><input id="styleFind" placeholder="编号、停车场或点位" aria-label="搜索目标屏幕">
        <button type="button" id="styleAll">全选可用屏</button><button type="button" id="styleSame">仅同规格</button>
        <button type="button" id="styleNone">清空</button><b id="selection"></b></div>
      <small>可勾选来源屏。测试占用、等待回执或排队中的屏幕不可选。筛选将取消隐藏项的勾选。</small>
      <div id="destinations" style="max-height:33vh;overflow:auto">${table("选择|设备 / 停车场|规格|当前参数|变更|发布条件",rows)}</div>
      <p id="different" hidden><label><input type="checkbox" id="acceptSize">已核对异规格或未知规格设备，确认使用所选画布和分区</label></p>
      <p><label><input id="publishStyle" type="checkbox" ${data.connected&&data.live&&!data.secondary?"":"disabled"}>保存后立即发布当前停车场余位</label>
      <small id="styleHint"></small></p>`,"确认保存",async()=>{
      const chosen=selection(),publish=$("publishStyle").checked;
      if(!chosen.length)throw Error("请选择目标屏幕");
      if(chosen.some(mismatch)&&!$("acceptSize").checked)throw Error("请先确认异规格设备");
      if(publish&&chosen.some(k=>!data.targets[k].canPublishStyle))throw Error("存在不可发布的屏幕，请取消勾选或仅保存");
      if(publish&&!confirm("即将保存并申请模拟发布 "+chosen.length+" 块屏幕。使用各自停车场最新有效余位，关闭时发 0。\n"+chosen.map(k=>data.targets[k].label).join("\n")))return;
      const result=await api("display-batch",{targets:chosen.map(k=>ref(k,data)),style,epoch:data.epoch,
        source:source?ref(source,data):null,template_id:preset?.id??null,publish,allow_mismatch:$("acceptSize").checked});
      panel.close();
      if(chosen.includes(key)&&result.changed)draft=null;
      await refresh();
      notice("已核对 "+result.count+" 块，更新 "+result.changed+" 块。"+(result.queued?result.queued+" 块已排队，请在发布监控核对回执。":"未申请现场发布。"));
    });
    panel.className="wide";
    const boxes=[...$("destinations").querySelectorAll("input")],kind=$("styleKind"),picker=$("styleSource");
    let style,source,preset;
    const selection=()=>boxes.filter(b=>b.checked&&!b.disabled).map(b=>b.value);
    const mismatch=k=>!data.targets[k].spec.startsWith(style.width+"×"+style.height+" ")||!!(source&&data.targets[k].spec!==data.targets[source].spec);
    function count(){
      const chosen=selection(),bad=chosen.filter(k=>!data.targets[k].canPublishStyle).length;
      $("selection").textContent="已选 "+chosen.length+" / "+ids.length+" 块";
      $("different").hidden=!chosen.some(mismatch);
      const real=$("publishStyle").checked,btn=$("lotForm").querySelector("footer .primary");
      btn.textContent=real?"保存并申请发布":"确认保存";
      btn.disabled=!chosen.length||!$("different").hidden&&!$("acceptSize").checked||real&&!!bad;
      $("styleHint").textContent=real?(bad?bad+" 块不满足发布条件，请取消相应选择或仅保存。":"遵守 示例发布间隔，排队超过 2 分钟失效。发布前将再次确认。"):
        ($("publishStyle").disabled?"当前入口未连接实发服务或总开关关闭。":"")+"仅保存参数，后续正常联动使用新参数。相同参数不会增加版本号。";
    }
    function draw(){
      const word=$("styleFind").value.trim().toLowerCase();
      for(const b of boxes){
        const k=b.value,t=data.targets[k],row=b.closest("tr");
        row.hidden=!(k+" "+t.label+" "+t.site).toLowerCase().includes(word);
        const busy=t.occupied||t.applying;
        b.disabled=busy||row.hidden;
        if(b.disabled)b.checked=false;
        row.querySelector("[data-fit]").innerHTML=(busy?tag("占用或排队","gray"):matches(style,[{style:t.profile.template||{}}]).length?"无变化":"更新")+(mismatch(k)?" "+tag("异规格","warn"):"");
        row.querySelector("[data-ready]").textContent=t.canPublishStyle?"可发布":!data.connected?"未连接发送服务":t.link;
      }
      $("acceptSize").checked=false;
      count();
    }
    function update(){
      source=kind.value==="screen"?picker.value:null;
      preset=kind.value==="preset"?templates.find(t=>String(t.id)===picker.value):null;
      style=source?data.targets[source].profile.template:preset?.style||data.defaults;
      $("styleSummary").innerHTML="<b>"+esc([style.width+"×"+style.height,style.font,style.size+" 点",titleFor("color",style.color),style.bold?"加粗":"常规",titleFor("decoder",style.decoder)+"解码"].join("　·　"))+"</b><small>分区 "+style.w+"×"+style.h+"　起点 ("+style.x+", "+style.y+")　"+esc(titleFor("horizontal",style.horizontal))+" / "+esc(titleFor("vertical",style.vertical))+"</small>";
      $("styleSummary").insertAdjacentHTML("beforeend","<details><summary>完整参数</summary><small>"+Object.entries(style).map(([k,v])=>esc(labels[k]||k)+" "+esc(String(titleFor(k,v)))).join("　·　")+"</small></details>");
      $("publishStyle").checked=false;
      boxes.forEach(b=>b.checked=false);
      draw();
    }
    kind.onchange=()=>{
      $("sourceLabel").hidden=kind.value==="default";
      picker.replaceChildren(...(kind.value==="screen"?list.map(id=>new Option(data.targets[id].label,id)):templates.map(t=>new Option(t.name,t.id))));
      update();
    };
    picker.onchange=update;
    $("styleFind").oninput=draw;
    $("destinations").onchange=()=>{$("acceptSize").checked=false;count()};
    $("publishStyle").onchange=$("acceptSize").onchange=count;
    for(const [id,fn] of Object.entries({styleAll:()=>true,styleSame:k=>!mismatch(k),styleNone:()=>false})){
      $(id).onclick=()=>{for(const b of boxes)b.checked=!b.disabled&&fn(b.value);$("acceptSize").checked=false;count()};
    }
    kind.value=templates.length?"preset":list.length?"screen":"default";
    kind.onchange();
  }
  function records(){
    const selectFilter=(name,title,options)=>`<label>${title}<select name="${name}">${opts({"":"全部",...options},criteria[name])}</select></label>`;
    $("top").innerHTML=`<section class="labBox"><form class="labFilter" id="labFilters">
      ${selectFilter("screen","屏幕设备",nameList())}${selectFilter("origin","来源",origins)}${selectFilter("result","结果",results)}
      ${selectFilter("lot","停车场",Object.fromEntries(Object.entries(state.lots).map(([k,l])=>[k,k+" "+l.name])))}
      <label>记录编号<input type="number" name="task" min="1" value="${attr(criteria.task||"")}"></label>
      <label>起始日期<input type="date" name="from" value="${attr(criteria.from||"")}"></label>
      <label>截止日期<input type="date" name="until" value="${attr(criteria.until||"")}"></label>
      <button class="primary">查询</button><button type="button" id="labClear">重置</button></form></section>`;
    $("content").innerHTML=historyTable();
    $("labClear").onclick=()=>{criteria={};page=1;refresh()};
    $("labFilters").onsubmit=e=>{
      e.preventDefault();
      const q=Object.fromEntries([...new FormData(e.target)].filter(([,v])=>v));
      if(q.from&&q.until&&q.from>q.until){$("error").textContent="请检查日期范围";return}
      if(q.from)q.start=q.from+"T00:00:00+08:00";
      if(q.until)q.end=q.until+"T23:59:59.999999+08:00";
      for(const k of ["start","end"])if(q[k])q[k]=new Date(q[k]).toISOString().slice(0,23)+(k==="start"?"000":"999")+"+00:00";
      criteria=q;page=1;refresh();
    };
  }
  function historyTable(){
    const max=Math.max(1,Math.ceil(log.total/10));
    const body=log.rows.map((r,i)=>tr(`<b>${r.id}</b><small>${time(r.at)}</small>`,esc(displayName(r)),esc(r.config.recovery|| (r.config.apply?"参数应用":origins[r.origin]))+(r.field?"":"（历史本地）"),`<b class="num">${value(r.digits)}</b>`,status(r),
      `<button class="link" data-detail-lab="${i}">详情</button>${r.note?tag("有备注","gray"):""}`)).join("");
    return `<section class="labTable"><div class="line pad"><h2>发布记录</h2><small>备注统一在详情中查看和编辑</small></div>`+
      (body?table("编号 / 记录时间|设备编号 / 停车场|来源|数字|记录结果|操作",body):'<p class="pad muted">暂无发布记录</p>')+
      `<footer><small>共 ${log.total} 条</small><div class="tools"><button data-step="-1" ${page<=1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
  }
  function detail(r){
    const s=r.config.style,fields=s?Object.keys(s).map(k=>tr(labels[k],esc(titleFor(k,s[k])))).join(""):"";
    form("发布详情 · "+r.id,`<p>${esc(displayName(r))}　${esc(r.config.title)}　${status(r)}</p>
      <p>设备服务商任务号 ${value(r.sno)}　${r.origin==="test"?"手动测试":version(r.version)}</p><p>接收 ${time(r.config.received)}　快照 ${time(r.config.snapshot)}</p><p>提交 ${time(r.at)}　完成 ${time(r.finished)}　数字 ${value(r.digits)}　操作人 ${esc(r.actor)}</p>
      ${r.origin==="test"?'<div id="detailRequest" class="requestBox"></div>':""}
      <label>备注<textarea id="trialMemo" rows="3" maxlength="240">${esc(r.note)}</textarea></label>${fields?table("参数|取值",fields):""}`,"保存备注",async()=>{
        await api("note",{task:r.id,note:$("trialMemo").value});panel.close();await refresh();
      });
    if(r.origin==="test")showRequest($("detailRequest"),r.config.request,r);
  }
  function monitor(){
    const list=Object.entries(state.targets),occupied=list.filter(([,t])=>t.profile.hold).length;
    const count=fn=>list.filter(([,t])=>fn(t)).length;
    $("top").innerHTML='<div class="cards">'+card("档案设备",list.length,"按设备编号统计")+
      card("参数不适配",count(t=>t.blockedStyle),"调整参数或等待余位变化")+card("单屏开启",count(t=>t.sendEnabled),"仍受模拟发布总开关控制")+
      card("测试占用",occupied,"结束测试后释放")+card("待应用",count(t=>t.profile.version&&t.lastSuccess?.version!==t.profile.version),"含尚未发布")+
      card("等待回执",count(t=>t.profile.pending),"自动与手动合计")+"</div>";control();
    const {lot="",online="",send=""}=monitorFilter;
    const lots=Object.keys(state.lots).sort().map(id=>[id,id+" · "+state.lots[id].name]);
    if(lot&&!["!","+"].includes(lot)&&!Object.hasOwn(state.lots,lot))lots.push([lot,lot+" · 已移除"]);
    const pick=(id,title,items,selected)=>'<label>'+title+'<select id="'+id+'" style="max-width:min(320px,72vw)">'+
      items.map(([v,label])=>'<option value="'+attr(v)+'"'+(selected===v?' selected':'')+'>'+esc(label)+'</option>').join("")+'</select></label>';
    const visible=list.filter(([,t])=>
      (!lot||(lot==="!"?!t.lot:lot==="+"?!!t.lot:t.lot===lot))&&
      (!online||online===(t.online===true?"online":t.online===false?"offline":"unknown"))&&
      (!send||send===(t.sendEnabled?"on":"off")));
    const bar='<div class="tools pad" style="align-items:end;padding-top:0">'+
      pick("pubLot","绑定停车场",[["","全部停车场"],["+","全部已绑定"],["!","未绑定"],...lots],lot)+
      pick("pubOnline","在线状态",[["","全部状态"],["online","在线"],["offline","离线"],["unknown","待核实"]],online)+
      pick("pubSend","单屏推送开关",[["","全部开关"],["on","已开启"],["off","已关闭"]],send)+
      '<button id="pubReset">重置</button><small id="pubCount" aria-live="polite">显示 '+visible.length+' / '+list.length+' 块 · 批量重新发布仅限筛选结果</small></div>';
    const rows=visible.sort((a,b)=>Number(b[1].occupied)-Number(a[1].occupied)).map(([k,t])=>tr(
      '<b>'+esc(t.label)+'</b><small>'+esc(t.owner)+" · "+(t.sendEnabled?"单屏已开":"单屏已关")+'</small>',
      t.online===true?tag("在线"):t.online===false?tag("离线","bad"):tag("待核实","gray"),
      '<b>'+version(t.profile.version)+'</b> / ' +(t.lastSuccess?version(t.lastSuccess.version):"—")+'<small>'+versionStatus(t)+'</small>',
      spaces(state.lots[t.lot]),last(t.lastSuccess),last(t.lastAuto),last(t.lastTest),
      esc(t.link)+limitWarning(state.lots[t.lot])+(t.cooling?'<small data-until="'+(Date.now()+t.cooldown*1000)+'"></small>':""),
      '<button class="link" data-screen-lab="'+k+'">参数详情</button><button class="link" data-apply-one="'+k+'" '+(state.secondary?'disabled':'')+'>重新发布</button>')).join("");
    $("content").innerHTML='<section class="labTable pubGrid"><div class="line pad"><div><h2>发布监控</h2><small>在线状态来自设备服务商最近可信同步，过期或缺失时显示待核实。发布成功以回执为准。</small></div>'+
      '<button class="primary" id="applyBatch" '+(state.secondary||!visible.length?"disabled":"")+'>批量重新发布</button></div>'+bar+
      table("设备 / 停车场|在线状态|保存 / 成功版本|当前余位|上次联动成功|最近联动尝试|最近手动测试|联动状态|操作",rows||'<tr><td colspan="9" style="text-align:center">没有符合条件的屏幕，请调整筛选条件</td></tr>')+'</section>';
    for(const id of ["pubLot","pubOnline","pubSend"])$(id).onchange=()=>{
      monitorFilter={lot:$("pubLot").value,online:$("pubOnline").value,send:$("pubSend").value};
      monitor();
      $(id).focus({preventScroll:true});
    };
    $("pubReset").onclick=()=>{monitorFilter={};monitor()};
    $("applyBatch").onclick=()=>manage(state,null,visible.map(([id])=>id));
    for(const b of document.querySelectorAll("[data-apply-one]"))b.onclick=()=>manage(state,b.dataset.applyOne);
  }
  setInterval(()=>{
    if(view!==10||document.hidden)return;
    for(const el of document.querySelectorAll("[data-until]")){
      const left=Math.ceil((Number(el.dataset.until)-Date.now())/1000);
      el.textContent=left>0?"剩余 "+left+" 秒":"间隔已到，等待刷新";
    }
  },1000);
  $("content").addEventListener("click",e=>{
    const b=e.target.closest("button");
    if(view<first||!b)return;
    if(b.dataset.detailLab!=null)detail(log.rows[b.dataset.detailLab]);
    if(b.dataset.screenLab&&state?.targets[b.dataset.screenLab]){
      const t=state.targets[b.dataset.screenLab];
      openPanel("参数详情",'<p><b>'+esc(t.label)+'</b>　'+version(t.profile.version)+'　'+versionStatus(t)+'</p>'+savedDetails(t,state));
      panel.querySelector("details").open=true;
    }
  });
  return {api,ref,refresh:load,select,reset,leave,inventory,configure,deviceButton,wireDevice,batch,manage,versionStatus,savedDetails,limitWarning};

})();
