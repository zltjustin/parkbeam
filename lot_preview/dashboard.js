"use strict";
const ParkingBoard=(()=>{
  let query="",filter="",source;
  const fmt=n=>n==null?"—":n.toLocaleString("zh-CN");
  const pct=(n,c)=>c?((c-n)*100/c).toFixed(1)+"%":"—";
  const styles=`<style>
  .board{--blue:#2563cb;--jade:#078577;display:grid;gap:16px;margin-bottom:16px}
  .board section,.board article{margin:0;min-width:0}
  .board .strip{background:#122e51;color:white;padding:14px 20px;border-radius:12px}
  .strip em{font-style:normal;color:#bdd3ef;margin-right:10px}
  .board .strip b{color:#7ce6cf}.board .strip b.dim{color:#ffda92}
  .board .counts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
  .board article{padding:17px 19px}.board strong{font-size:29px;line-height:1.2;margin:9px 0}
  .board strong i{font:500 15px Arial;color:#607590}
  .board .split{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(320px,1fr);gap:16px}
  .board .split.equal{grid-template-columns:repeat(2,minmax(0,1fr))}
  .board .pad{padding:16px 19px}.board .row{display:flex;align-items:center;gap:12px;justify-content:space-between}
  .board .issue{display:flex;align-items:center;justify-content:space-between;width:100%;text-align:left;border:0;border-radius:0;border-top:1px solid #ecf0f5;padding:12px 20px}
  .issue b{color:#a04416}.issue:hover{background:#f4f8ff}
  .board .plot{display:flex;height:165px;gap:2px;align-items:stretch;margin:14px 19px 0;border-bottom:1px solid #cfd9e6;background:repeating-linear-gradient(to top,#eaf0f6 0 1px,transparent 1px 25%)}
  .plot div{flex:1;display:flex;align-items:end;justify-content:center;gap:1px;position:relative}
  .plot div:hover,.plot div:focus{background:#eff5fe}.plot i{width:36%;border-radius:3px 3px 0 0}
  .plot span{position:absolute;top:100%;font-size:11px;color:#617489;margin-top:6px}
  .board .key{font-size:13px}.board .key b{margin-left:10px}
  .board .hint{margin:34px 19px 16px;display:block}
  .board td,.board th,.rtGrid td,.rtGrid th{padding:11px 13px}
  .rtGrid table{width:100%}.rtGrid th:first-child,.rtGrid td:first-child{position:sticky;left:0;background:#fff;z-index:1;box-shadow:1px 0 #edf0f5}
  .rtGrid td small,.board td small{display:block;font-size:12px}
  .rtGrid [data-over-limit]{font-size:13px;margin:0}.rtGrid [data-over-limit] .num{color:inherit}
  .rtGrid meter{display:block;width:78px;height:9px}.rtGrid [data-ratio]{font-weight:600}
  @media(max-width:1150px){.board .counts{grid-template-columns:repeat(2,minmax(0,1fr))}.board .split,.board .split.equal{grid-template-columns:minmax(0,1fr)}}
  @media(max-width:550px){.board .counts{grid-template-columns:1fr}.board .strip{align-items:start;flex-direction:column}.board .plot{height:120px}}
  </style>`;
  function model(d){
    return d.registry.map(l=>{
      const r=d.current[l.id],b=r&&JSON.parse(r.body),n=b?.freeCount;
      const over=overCapacity(b?.status,n,l.capacity);
      const valid=l.enabled&&b?.status==="OPEN"&&l.capacity>0&&Number.isInteger(n)&&n>=0&&!over;
      const state=!l.enabled?"停用":!b?"待初始化":over?"超限":b.status==="CLOSED"?"关闭":b.status!=="OPEN"||!Number.isInteger(n)||n<0?"无法确认":!l.capacity?"缺总数":"正常";
      return {l,r,b,n,over,valid,state};
    });
  }
  function drawRows(){
    const rows=model(source).filter(x=>(!query||(x.l.id+" "+x.l.name).toLowerCase().includes(query.toLowerCase()))&&
      (!filter||(filter==="异常"?x.over||["无法确认","缺总数","待初始化"].includes(x.state):filter==="超限"?x.over:x.state===filter)));
    const stamp=v=>v?time(v).slice(11)+"<small>"+time(v).slice(0,10)+"</small>":"—";
    const body=rows.map(({l,r,b,n,valid,state,over})=>tr(
      "<b>"+esc(l.name)+"</b><small>"+esc(l.id)+"</small>",fmt(l.capacity),capacityReading(l,b,false),
      valid?'<span data-ratio>'+pct(n,l.capacity)+'</span><meter min="0" max="'+l.capacity+'" value="'+(l.capacity-n)+'"></meter>':"—",
      change(b,r?.previous),l.screens+" 块",status(b),tag(state,state==="正常"?"":over?"bad":["停用","关闭"].includes(state)?"gray":"warn"),
      stamp(r?.observed),stamp(r?.received),age(source.now,r?.received))).join("");
    $("rtCount").textContent=rows.length+" / "+source.registry.length+" 个停车场";
    $("rtList").innerHTML=table("停车场 / 编号|总车位|余位|使用率|余位变化|关联屏幕|运营状态|数据状态|平台采集时间|服务器接收时间|距更新",body).replace("暂无符合条件的事件","没有符合条件的停车场");
  }
  function realtime(d){
    source=d;
    if(!$("rtList")){
      $("top").innerHTML=styles+'<section class="line pad"><div class="tools"><input id="rtFind" aria-label="搜索停车场" placeholder="编号或停车场名称"><select id="rtState" aria-label="数据状态">'+["","异常","超限","待初始化","无法确认","缺总数","正常","关闭","停用"].map(v=>'<option value="'+v+'">'+(v||"全部状态")+'</option>').join("")+'</select><button id="rtReset">重置</button></div><b id="rtCount"></b></section>';
      $("content").innerHTML='<section class="rtGrid" id="rtList"></section><p class="muted">余位变化与上次已更新事件比较。超限值保留原始记录，暂停自动下发。使用率仅统计已启用、开放且余位和总车位有效的停车场。</p>';
      $("rtFind").value=query;$("rtState").value=filter;
      $("rtFind").oninput=e=>{query=e.target.value.trim();drawRows()};
      $("rtState").onchange=e=>{filter=e.target.value;drawRows()};
      $("rtReset").onclick=()=>{query=filter=$("rtFind").value=$("rtState").value="";drawRows()};
    }
    drawRows();
  }
  function trend(hours){
    if(!hours)return '<p class="pad">趋势暂不可用</p>';
    const max=Math.max(1,...hours.flatMap(h=>[h.received,h.sent]));
    const bar=(n,c)=>'<i style="background:var(--'+c+');height:'+(n?Math.max(1,n*100/max):0)+'%"></i>';
    const bars=hours.map((h,i)=>{
      const label=h.hour+' 时 · 接收 '+h.received+' 条 · 发布 '+h.sent+' 次';
      return '<div tabindex="0" title="'+label+'" aria-label="'+label+'">'+bar(h.received,"blue")+bar(h.sent,"jade")+(i%3===0||i===23?'<span>'+h.hour+'</span>':'')+'</div>';
    }).join("");
    return '<div class="plot">'+bars+'</div><small class="hint" id="hourHint">北京时间 · 当前小时未结束 · 纵轴上限 '+fmt(max)+' · 悬停查看明细</small>';
  }
  async function draw(d,page,ticket,delayed){
    if(page===1)return realtime(d);
    const fetchData=async url=>{
      const r=await fetch(url,{signal:AbortSignal.timeout(4500)});
      if(!r.ok)throw Error();
      return r.json();
    };
    const [stats,display,monitor]=await Promise.all(["/demo/panels/dashboard","/demo/panels/state","/demo/runtime"].map(url=>fetchData(url).catch(()=>null)));
    if(ticket!==seq||view!==0)return;
    const lots=model(d),valid=lots.filter(x=>x.valid);
    const count=fn=>lots.filter(fn).length;
    const total=lots.reduce((a,x)=>a+(x.l.capacity||0),0),cap=valid.reduce((a,x)=>a+x.l.capacity,0),free=valid.reduce((a,x)=>a+x.n,0);
    const screens=Object.values(display?.targets||{}),online=screens.filter(t=>!t.offline).length,bound=screens.filter(t=>t.lot).length;
    const results=stats?.results||{},sent=Object.values(results).reduce((a,n)=>a+n,0);
    const failures=(results.failed||0)+(results.offline||0),success=results.success||0;
    const issue=[];
    function add(label,n,v,f=""){
      if(n)issue.push('<button class="issue" data-view="'+v+'" data-check="'+f+'"><span>'+esc(label)+'</span><b>'+esc(n)+'　›</b></button>');
    }
    const service=d.snapshot&&!delayed&&d.service==="active";
    const fresh=monitor&&Math.abs(Date.parse(d.now)-Date.parse(monitor.at))<900000;
    const sync=fresh&&!monitor.issues.some(([key])=>key==="sync"||key==="screen-status");
    add("接收服务或快照",service?0:"待核查",7);
    add("余位超过总车位",count(x=>x.over),1,"超限");
    add("停车场待初始化",count(x=>x.state==="待初始化"),1,"待初始化");
    add("余位无法确认",count(x=>x.state==="无法确认"),1,"无法确认");
    add("屏幕离线或状态过期",display?screens.length-online:"读取失败",6);
    add("今日发布失败",failures,9);
    add("待确认或其他发布结果",stats?sent-success-failures:"统计不可用",9);
    add("运行监控",fresh?0:"数据待核实",7);
    for(const [code] of monitor?.issues||[])if(/backup|pending|budget|sync|screen-status/.test(code))add(monReason(code),"查看",7);
    const item=(name,value,ok)=>'<div><em>'+name+'</em><b class="'+(ok?'':'dim')+'">'+value+'</b></div>';
    const metric=(name,value,note)=>'<article><small>'+name+'</small><strong>'+value+'</strong><small>'+note+'</small></article>';
    const ratio=(a,b)=>fmt(a)+' <i>/ '+fmt(b)+'</i>';
    const header=(name,v,label)=>'<div class="line pad"><h2>'+name+'</h2><button class="link" data-view="'+v+'">'+label+' ›</button></div>';
    const events=stats?.recent.map(([at,id,result])=>tr(time(at).slice(5),esc(d.lots[id]||id),result==="STALE"?tag("迟到","warn"):tag("已更新"))).join("");
    const pub=stats?.publications.map(([at,id,result])=>tr(time(at).slice(5),esc(id),tag(({success:"成功",failed:"失败",offline:"离线失败",unknown:"结果不明",waiting:"待回执",timeout:"超时",invalid:"回执异常",late:"回执迟到"})[result]||"待核实",result==="success"?"":"warn"))).join("");
    const activity=(title,v,label,heads,rows)=>'<section>'+header(title,v,label)+(stats?table(heads,rows).replace("暂无符合条件的事件","暂无记录"):'<p class="pad">记录暂不可用</p>')+'</section>';
    $("top").innerHTML=styles+'<div class="board"><div class="line strip">'+
      item("上游数据平台接收",service?"运行中":"待核实",service)+item("设备服务商状态同步",sync?"正常":"待核实",sync)+item("模拟发布总开关",display?(display.live?"已开启":"已关闭"):"未知",display?.live)+item("最近接收",d.last?time(d.last).slice(5):"暂无",!!d.last)+'</div><div class="counts">'+
      metric("已启用 / 全部停车场",ratio(count(x=>x.l.enabled),lots.length),"开放 "+count(x=>x.l.enabled&&x.b?.status==="OPEN")+"　关闭 "+count(x=>x.l.enabled&&x.b?.status==="CLOSED")+"　待初始化 "+count(x=>x.state==="待初始化"))+
      metric("在线 / 全部屏幕",display?ratio(online,screens.length):"—",display?"绑定 "+bound+"　未绑定 "+(screens.length-bound)+"　离线或过期 "+(screens.length-online):"状态不可用")+
      metric("有效余位 / 纳入车位",cap?ratio(free,cap):"—","使用率 "+pct(free,cap)+" · "+valid.length+" 个有效场 · 总车位 "+fmt(total))+
      metric("今日接收 / 发布任务",ratio(d.today,stats?sent:null),"迟到 "+d.stale+"　"+(stats?"发布成功 "+success+"　失败 "+failures:"发布统计暂不可用"))+'</div></div>';
    $("content").innerHTML='<div class="board" id="cockpit"><div class="split"><section><div class="line pad"><h2>近 24 小时业务趋势</h2><div class="key"><b style="color:var(--blue)">● 接收</b><b style="color:var(--jade)">● 发布</b></div></div>'+trend(stats?.hours)+'</section><section>'+header("需要关注",7,"运行监控")+(issue.join("")||'<p class="pad">暂无异常提醒</p>')+'</section></div><div class="split equal">'+
      activity("最近接收",2,"接收历史","接收时间|停车场|结果",events)+activity("最近发布",9,"发布记录","任务时间|屏幕|结果",pub)+'</div><div class="line"><small>有效余位仅计已启用、开放且余位未超限的有效车场。发布含手动测试和自动任务，不含已取消任务。</small><div><button class="link" data-view="1">实时数据 ›</button><button class="link" data-view="3">异常检查 ›</button></div></div></div>';
    for(const node of document.querySelectorAll("#cockpit [data-check]"))node.onclick=()=>{query="";filter=node.dataset.check};
    for(const node of document.querySelectorAll(".plot div"))node.onfocus=node.onmouseenter=()=>{$("hourHint").textContent=node.title};
  }
  return {draw:(...args)=>Promise.resolve(draw(...args)).catch(()=>{if(seq===args[2])$("error").textContent="概览数据暂不可用，请刷新重试"}),reset(){filter=query="";source=null}};
})();
