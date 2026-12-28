"use strict";
const Display=(()=>{
  const root="/demo/panels/";
  const first=document.querySelector('script[src="/aligned.js"]')?8:7;
  const results={success:"执行成功",offline:"离线失败",waiting:"等待回执",timeout:"超时待核",unknown:"响应丢失",late:"忽略迟到回执",invalid:"回执格式异常"};
  const origins={test:"手动试验",auto:"余位联动",restore:"恢复画面"};
  const labels={digits:"数字",size:"字号",bold:"加粗",font:"字体",color:"文字颜色",kind:"播放项",channels:"屏彩类型",width:"画布宽度",height:"画布高度",w:"区宽",h:"区高",x:"起点 X",y:"起点 Y",generation:"协议",mode:"发送方式",program:"节目号",region:"分区号",pad:"补位",decoder:"解码",horizontal:"水平对齐",vertical:"垂直对齐"};
  const choices={color:{65280:"绿色",255:"红色",65535:"黄色",16711680:"蓝色",16711935:"紫色",16776960:"青色",16777215:"白色"},channels:{1:"单基色",2:"双基色",3:"三基色"},kind:{raster:"图片字幕",text:"普通文本"},generation:{GEN_B:"示例 B",GEN_A:"示例 A"},mode:{program:"完整节目",refresh:"实时刷新"},horizontal:{left:"居左",center:"居中",right:"居右"},vertical:{top:"顶部",center:"居中",bottom:"底部"},decoder:{server:"服务器",card:"控制卡"},font:Object.fromEntries(["微软雅黑","宋体","黑体","楷体","幼圆","隶书","华文琥珀"].map(n=>[n,n]))};
  const titleFor=(k,v)=>choices[k]?.[v]??(typeof v==="boolean"?(v?"是":"否"):v);
  const opts=(o,v)=>Object.entries(o).map(([k,n])=>`<option value="${attr(k)}" ${String(v)===k?"selected":""}>${esc(n)}</option>`).join("");
  let state,key="SIM-A",draft=null,log,baseline=null,busy=false,criteria={},scale=8,grid=true,advanced=false,info="";
  const target=()=>state.targets[key],profile=()=>target().profile;
  const identity=()=>({screen:key,revision:profile().revision,binding:target().binding});
  const config=()=>({...draft,...identity(),nonce:crypto.randomUUID()});
  const value=n=>n==null?"—":esc(n);
  const status=r=>tag(results[r],r==="success"?"":r==="late"?"gray":"warn");
  const nameList=()=>Object.fromEntries(Object.entries(state.targets).map(([k,t])=>[k,t.label+" · "+t.spec]));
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
  function start(){
    const [width,height]=target().spec.match(/\d+/g)?.map(Number)||[48,32];
    draft={title:"数字显示测试",digits:"135",outcome:"success",style:{...state.defaults,width,height,w:width,h:height,channels:target().spec.includes("单绿")?1:target().spec.includes("全彩")?3:2}};
    baseline=null;info="";
  }
  function use(c){
    draft={title:c.title,digits:c.digits??draft.digits,outcome:c.outcome||"success",style:{...c.style}};
    info="已载入，可继续调整";render();
  }
  function select(k){key=k;draft=null;baseline=null;info="";go(first)}
  function leave(){if(view!==first+1)criteria={};if(view!==first)baseline=null}
  function reset(){state=null;draft=null;log=null;key="SIM-A";baseline=null;criteria={};info=""}
  async function load(ticket){
    try{
      const snapshot=await api("state");
      if(ticket!==seq)return;
      state=snapshot;
      if(!target()){key="SIM-A";draft=null}
      if(!draft)start();
      if(view!==first+2){
        const filter=view===first?{screen:key,origin:"test"}:{...criteria};
        delete filter.from;delete filter.until;
        const data=await api("records?"+new URLSearchParams({...filter,page}));
        if(ticket!==seq)return;
        log=data;
        if(page>1&&!log.rows.length){page=1;return refresh()}
      }
      $("stamp").textContent="本机模拟 · "+time(state.at).slice(11);
      $("stamp").className="";$("error").textContent="";
      if(view===first)render();
      if(view===first+1)records();
      if(view===first+2)monitor();
    }catch(e){if(ticket===seq)$("error").textContent=e.message||"读取失败"}
  }
  function diff(a,b){
    if(!a||!b)return "暂无对照试验";
    const first={digits:a.digits,...a.style},second={digits:b.digits,...b.style};
    return Object.keys(labels).filter(k=>first[k]!==second[k]).map(k=>`${labels[k]} ${titleFor(k,first[k])} → ${titleFor(k,second[k])}`).join("　·　")||"显示参数相同";
  }
  function field(k){
    const v=draft.style[k],id="lab_"+k,list=choices[k];
    const input=list?`<select id="${id}">${opts(list,v)}</select>`:typeof v==="boolean"?`<input type="checkbox" id="${id}" ${v?"checked":""}>`:`<input type="number" id="${id}" step="1" value="${attr(v??"")}">`;
    return `<label>${labels[k]}${input}</label>`;
  }
  const fields=str=>str.split(" ").map(field).join("");
  function render(){
    const t=target(),p=profile(),s=draft.style,lot=state.lots[t.lot],current=lot?.status==="OPEN"?lot.spaces:null;
    const pending=p.pending?`<div>任务 SIM-${p.pending} 尚未核清，先模拟补充回执。</div><button data-control="resolve">模拟确认成功</button><button data-control="reject">模拟确认失败</button>`:`<button data-control="restore">结束测试并恢复</button>`;
    const enabled=p.enabled&&p.binding?.[0]===t.binding;
    $("top").innerHTML=`<div class="labTarget"><b>测试对象</b><select id="labTarget" aria-label="测试对象">${opts(nameList(),key)}</select>
      <small>${key}　${t.lot?esc(t.lot+" · "+(lot?.name||"")):"未绑定停车场"}</small>${tag("仅模拟 · 无实屏连接","gray")}</div>`;
    $("content").innerHTML=`<div class="labCols">
      <section class="labBox"><div class="line labTitle"><h2>显示参数</h2><button class="link" id="resetLab">重置草稿</button></div>
        <div id="labInputs"><div class="labGrid">
          <label>试验名称<input id="labTitle" maxlength="48" value="${attr(draft.title)}"></label>
          <label>显示数字<input id="labDigits" class="labInput" maxlength="10" inputmode="numeric" value="${attr(draft.digits)}"></label>
          ${fields("width height kind size font color horizontal vertical channels bold")}</div>
        <details id="advancedLab" ${advanced?"open":""}><summary>分区与高级参数</summary>
          <div class="labGrid quad">${fields("x y w h")}</div>
          <button class="link" id="coverLab">分区铺满画布</button>
          <div class="labGrid">${fields("generation mode program region decoder pad")}</div>
          <small>示例 A刷新仅模拟单页文本。屏彩与协议用于对比，不仿真固件。</small>
        </details></div>
        <div class="labAct"><button data-act="draft">保存草稿</button><button id="readDraft" ${p.draft?"":"disabled"}>载入草稿</button>
        <button data-act="template" ${p.hold?"disabled":""}>保存为模板</button></div>
      </section>
      <div><section class="labBox"><div class="line labTitle"><h2>点阵预览</h2>
        <div class="tools"><label><input type="checkbox" id="ledGrid" ${grid?"checked":""}>网格</label>
        <select id="ledScale" aria-label="预览倍率">${opts({4:"4 倍",8:"8 倍",12:"12 倍"},scale)}</select></div></div>
        <div class="labCenter"><canvas id="ledCanvas" role="img" aria-label="虚拟点阵屏"></canvas></div>
        <div id="labRead" class="labRead"></div>
        <p class="dim">本机字体近似渲染，虚线为分区。预览不代表现场效果。</p>
        <div id="labDiff" class="labDiff"></div>
        ${p.hold?`<div class="hold">测试接管中 · 暂停本屏余位联动　${pending}</div>`:""}
        <div class="line"><label>模拟结果<select id="labOutcome">${opts(results,draft.outcome)}</select></label>
        <div class="labAct"><button data-act="check">校验参数</button><button id="trialSend" class="primary" data-act="trial">模拟发送</button></div></div>
        <p id="labResult" role="status">${esc(info)}</p>
      </section>
      <section class="labBox"><div class="line"><h2>虚拟屏状态</h2>${tag(t.offline?"模拟离线":({online:"模拟在线",offline:"模拟离线",unknown:"状态未知"})[p.link],p.link!=="online"||t.offline?"warn":"")}</div>
        <p>当前画面 <b class="num">${value(p.shown)}</b>　停车余位 <b>${value(current)}</b>　${p.version?"模板 v"+p.version:"尚未保存模板"}</p>
        <div class="labCenter liveBoard" id="liveBoard" hidden><canvas id="currentDisplay" role="img"></canvas></div>
        <p class="dim">联动状态 · ${esc(t.blocked||"已启用，按余位变化更新")}。${t.offline?"请在屏幕管理的离线记录中恢复。":""}</p>
        <div class="tools">
          <button id="readTemplate" ${p.template?"":"disabled"}>载入模板</button>
          <button data-control="${enabled?"pause":"enable"}" ${!p.template||!t.lot||p.hold?"disabled":""}>${enabled?"暂停联动":"启用联动"}</button>
          <button data-control="${p.link==="offline"?"up":"down"}">${p.link==="offline"?"恢复在线":"模拟离线"}</button>
          <button data-control="${p.link==="unknown"?"fresh":"stale"}">${p.link==="unknown"?"恢复可信":"模拟未知"}</button>
          <button id="lotExample" ${lot?.enabled?"":"disabled"}>模拟余位变化</button>
        </div></section></div></div>
      ${historyTable(true)}`;
    $("labTarget").onchange=e=>select(e.target.value);
    $("advancedLab").ontoggle=e=>advanced=e.target.open;
    $("labOutcome").onchange=e=>draft.outcome=e.target.value;
    $("ledGrid").onchange=e=>{grid=e.target.checked;paint()};
    $("ledScale").onchange=e=>{scale=+e.target.value;paint()};
    $("resetLab").onclick=()=>{start();render()};
    $("readDraft").onclick=()=>use(p.draft);
    $("readTemplate").onclick=()=>use({...draft,style:p.template});
    $("lotExample").onclick=()=>form("模拟余位变化 · "+t.lot,`<p>更新本地示例停车场，已启用联动的虚拟屏会同步更新。</p><label>可用车位<input type="number" id="sampleNumber" min="0" max="2147483647" value="${current??0}" required></label>`,"更新示例余位",async()=>{
      const res=await post(first===7?"/demo/simulate":root+"sample",{id:t.lot,status:"OPEN",spaces:+$("sampleNumber").value});
      if(res.status===401)return showLogin(false);
      if(!res.ok)throw Error("模拟失败，请检查停车场授权及数字");
      panel.close();info="本地余位已更新";await refresh();
    });
    $("coverLab").onclick=()=>{Object.assign(s,{x:0,y:0,w:s.width,h:s.height});render()};
    $("labInputs").oninput=e=>{
      const el=e.target;
      if(el.id==="labDigits")draft.digits=el.value;
      else if(el.id==="labTitle")draft.title=el.value;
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
    if(p.shown!=null&&p.shownStyle){
      $("liveBoard").hidden=false;
      drawPixels($("currentDisplay"),p.shownStyle,p.shown,4,false);
    }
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
    const c=baseline||log.rows[0];
    $("labDiff").textContent=c?`对比 SIM-${c.id}　${diff(c.config,draft)}`:"首轮试验后可对比参数变化";
    const fail=msg=>{box.className="labRead fail";box.textContent=msg;$("trialSend").disabled=true};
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
    drawPixels(canvas,s,num,scale,grid);
    box.className="labRead";
    box.textContent=`${s.width} × ${s.height} 点　·　预计占用 ${width} × ${s.size}　·　输入 ${num} → 显示 ${num}`+(s.pad?`　补 ${Math.floor((s.w-width)/cell)} 位空格`:"");
    $("trialSend").disabled=!!profile().pending||profile().link==="unknown"||!draft.title.trim();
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
    canvas.setAttribute("aria-label","模拟显示 "+num);
  }
  function historyTable(tests){
    const max=Math.max(1,Math.ceil(log.total/10));
    const body=log.rows.map((r,i)=>{
      const s=r.config.style;
      const style=s?`${s.width}×${s.height} · ${s.size} 点 · ${titleFor("color",s.color)}`:"恢复基准";
      return tr(`<b>SIM-${r.id}</b><small>${time(r.at)}</small>`,esc(r.screen)+`<small>${esc(r.lot||"未绑定")}</small>`,
        esc(tests?r.config.title:origins[r.origin]),`<b class="num">${value(r.digits)}</b>`,style,status(r.result)+`<small>${esc(r.note)}</small>`,
        `<button class="link" data-detail-lab="${i}">详情${r.origin==="test"?" / 备注":""}</button>`+
        (tests?`<button class="link" data-compare="${i}">对比</button><button class="link" data-reuse="${i}">复用</button>`:""));
    }).join("");
    return `<section class="labTable"><div class="line pad"><h2>${tests?"本屏试验记录":"本地任务"}</h2><small>${tests?"点击对比，将所选参数与当前草稿比较":"以下仅为模拟任务，无设备服务商回执"}</small></div>`+
      (body?table(`任务 / 时间|虚拟屏 / 停车场|${tests?"试验名称":"来源"}|数字|参数|模拟结果|操作`,body):`<p class="pad muted">${tests?"尚未生成试验，点击模拟发送开始。":"没有符合条件的本地记录。"}</p>`)+
      `<footer><small>共 ${log.total} 条</small><div class="tools"><button data-step="-1" ${page<=1?"disabled":""}>上一页</button>${page} / ${max}<button data-step="1" ${page>=max?"disabled":""}>下一页</button></div></footer></section>`;
  }
  function records(){
    const selectFilter=(name,title,options)=>`<label>${title}<select name="${name}">${opts({"":"全部",...options},criteria[name])}</select></label>`;
    $("top").innerHTML=`<section class="labBox"><form class="labFilter" id="labFilters">
      ${selectFilter("screen","虚拟屏",nameList())}${selectFilter("origin","来源",origins)}${selectFilter("result","结果",results)}
      ${selectFilter("lot","停车场",Object.fromEntries(Object.entries(state.lots).map(([k,l])=>[k,k+" "+l.name])))}
      <label>编号 SIM-<input type="number" name="task" min="1" value="${attr(criteria.task||"")}"></label>
      <label>起始日期<input type="date" name="from" value="${attr(criteria.from||"")}"></label>
      <label>截止日期<input type="date" name="until" value="${attr(criteria.until||"")}"></label>
      <button class="primary">查询</button><button type="button" id="labClear">重置</button></form></section>`;
    $("content").innerHTML=historyTable(false);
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
  function monitor(){
    const list=Object.entries(state.targets),count=fn=>list.filter(([,t])=>fn(t.profile)).length;
    $("top").innerHTML='<div class="cards">'+card("已启用联动",count(p=>p.enabled),"按变化生成任务")+
      card("接管中",count(p=>p.hold),"结束测试后恢复")+card("待核实",count(p=>p.pending),"仅保留最新余位")+
      card("模拟成功",state.stats.success||0,"最近 "+time(state.last))+card("累计异常",["offline","invalid","late"].reduce((n,k)=>n+(state.stats[k]||0),0),"离线、格式异常或迟到")+"</div>";
    const rows=list.sort((a,b)=>Number(!!b[1].profile.revision)-Number(!!a[1].profile.revision)).map(([k,t])=>{
      const p=t.profile;
      return tr(esc(t.label),esc(t.lot||"—"),p.version||"—",value(state.lots[t.lot]?.spaces),value(p.shown),p.pending?"SIM-"+p.pending:"—",t.blocked?tag(esc(t.blocked),p.hold||p.enabled?"warn":"gray"):tag("联动中"),`<button class="link" data-screen-lab="${k}">查看参数</button>`);
    }).join("");
    $("content").innerHTML=`<section class="labTable"><div class="line pad"><h2>模拟发布服务</h2><small>仅本地 · 不读取设备服务商实时状态</small></div>${table("对象|停车场|模板版本|目标余位|当前画面|待核任务|状态|操作",rows)}</section>`;
  }
  function detail(r){
    const s=r.config.style,fields=s?Object.keys(s).map(k=>tr(labels[k],esc(titleFor(k,s[k])))).join(""):"";
    const notes=`<label>观察记录 · 限 240 字<textarea id="trialMemo" rows="3" maxlength="240" placeholder="数字、颜色、居中、裁切、残影等">${esc(r.note)}</textarea></label>`;
    const summary=`<p>${esc(r.screen)}　${esc(r.config.title)}　${status(r.result)}</p>
      <p>提交 ${time(r.at)}　完成 ${time(r.finished)}　耗时 ${r.finished?(Date.parse(r.finished)-Date.parse(r.at))+" ms":"待核实"}</p>
      <p>原始模拟结果 ${results[r.initial]} · 目标数字 ${value(r.digits)} · 操作人 ${esc(r.actor)}</p>`;
    if(r.origin==="test")form("试验 SIM-"+r.id,summary+notes+table("参数|取值",fields),"保存观察记录",async()=>{
      await api("note",{task:r.id,note:$("trialMemo").value});panel.close();await refresh();
    });
    else openPanel("模拟任务 SIM-"+r.id,summary+(s?table("参数|取值",fields):""));
  }
  async function act(b){
    const {act,control,compare,reuse,detailLab,screenLab}=b.dataset;
    if(screenLab)return select(screenLab);
    if(detailLab!=null)return detail(log.rows[detailLab]);
    if(compare!=null){baseline=log.rows[compare];paint();$("labDiff").scrollIntoView({block:"center"});return}
    if(reuse!=null){use(log.rows[reuse].config);$("title").scrollIntoView();return}
    if(busy||(!act&&!control))return;
    const ticket=seq;
    const payload=control?{...identity(),action:control,task:profile().pending}:config();
    if(act==="template"&&!confirm("保存当前显示参数为新模板？联动将暂停，需重新启用。"))return;
    if(control==="enable"&&!confirm("启用模拟联动并核对当前余位？"))return;
    busy=true;b.disabled=true;
    try{
      const data=await api(act||"control",payload);
      if(ticket!==seq)return;
      if(act==="check"){ $("error").textContent=""; $("labResult").textContent="校验通过，显示数字 "+data.digits;return }
      info=act==="trial"?`SIM-${data.task} · ${results[data.result]} · 仅本机`:act==="draft"?"本屏草稿已保存":act==="template"?"模板已保存，确认后可启用联动":data.task?`已生成联动任务 SIM-${data.task}`:"虚拟屏状态已更新";
      page=1;await refresh();
    }catch(e){if(ticket===seq){$("error").textContent=e.message;$("labResult").textContent=e.message}}
    finally{busy=false;b.disabled=false}
  }
  $("content").addEventListener("click",e=>{
    const b=e.target.closest("button");
    if(view>=first&&b)act(b).catch(e=>{$("error").textContent=e.message});
  });
  return {refresh:load,select,reset,leave};
})();
