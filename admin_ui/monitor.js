"use strict";
const monNames={inbox:"数据接收库",config:"停车场配置库",status:"屏幕状态库",publication:"屏幕发布库",snapshot:"管理快照库",watch:"运行巡检库",errors:"错误请求库"};
const monTasks={
  ingress:["上游数据接收","持续运行"],sandbox:["本地管理","持续运行"],"admin-https":["HTTPS 管理","持续运行"],
  "screen-status":["设备服务商状态同步","约 5 分钟"],"admin-snapshot":["快照更新","约 10 秒"],
  "inbox-backup":["每日备份","每日 02:00"],"config-backup":["配置版本检查","约 30 秒"],
  "retain-admin":["管理历史清理","每日 03:15"],"retain-snapshot":["接收历史清理","每日 03:15"],
  "ingress-watch":["运行巡检","5 分钟"],"runtime-monitor":["监控采集","5 分钟"]};
const monWarnings={
  relations:"跨库关联存在异常","relations unknown":"跨库关联巡检暂不可用",
  pubExpiry:"发布未决任务到期检查异常",pubStats:"发布统计暂不可用",receiptScan:"设备服务商回执扫描异常",publisher:"屏幕发布线程异常或状态不可用",receipt:"存在超过 10 分钟的未决发布任务",
  budget:"备份占用达到 6 GiB",root:"磁盘可用空间低于 4 GiB",forecast:"按近期增长预计 30 天内可用空间低于 4 GiB",
  "publication pending":"发布配置备份超时或版本无法核对","publication schema":"发布库尚未启用版本跟踪",
  "config pending":"配置备份超时或版本无法核对","backup failure":"备份任务报错或存在未完成文件",
  "watch stale":"巡检记录已过期","watch error":"巡检无法获取数据",sync:"设备服务商最近同步失败或延迟",
  "snapshot delay":"管理快照延迟超过 120 秒",rotation:"存在未开启的自动清理项目"};
function monReason(code){
  if(monWarnings[code])return monWarnings[code];
  if(monTasks[code])return monTasks[code][0]+"停止或执行异常";
  const [key,...rest]=code.split(" ");
  return (monNames[key]||"监控")+({"below two":"有效备份不足 2 份","missing or changed":"备份文件缺失或变动","daily overdue":"日备份缺失或超过 28 小时",size:"达到容量预警值"}[rest.join(" ")]||"需核查");
}
function monBytes(n){
  if(!Number.isFinite(n))return "—";
  let i=0;
  while(Math.abs(n)>=1024&&i<4){n/=1024;i++}
  return +n.toFixed(2)+" "+["B","KiB","MiB","GiB","TiB"][i];
}
const monSum=rows=>rows.reduce((n,p)=>n+p.bytes,0);
const monSection=(title,note,body)=>`<section><div class="line pad"><h2>${title}</h2><small>${note}</small></div>${body}</section>`;
function monGraph(days,key,span){
  const latest=Date.parse(days.at(-1).day);
  const points=days.map(d=>({x:500-480*(latest-Date.parse(d.day))/86400000/(span-1),v:d.sizes[key]??d[key],day:d.day}))
    .filter(p=>p.x>=19&&Number.isFinite(p.v));
  if(points.length<2)return '<p class="pad muted">暂无跨日趋势，累计两个采集日后显示。</p>';
  const low=Math.min(...points.map(p=>p.v)),high=Math.max(...points.map(p=>p.v));
  points.forEach(p=>p.y=high===low?72:128-108*(p.v-low)/(high-low));
  const marks=points.map((p,i)=>{
    const a=points[i-1];
    return (a&&p.x-a.x<=481/(span-1)?`<line x1="${a.x}" y1="${a.y}" x2="${p.x}" y2="${p.y}" stroke="#2062ce" stroke-width="2.5"/>`:"")+
      `<circle cx="${p.x}" cy="${p.y}" r="4" fill="#2062ce"><title>${esc(p.day)} · ${monBytes(p.v)}</title></circle>`;
  }).join("");
  return `<div class="line"><small>最高 ${monBytes(high)}</small><small>最低 ${monBytes(low)}</small></div>
    <svg viewBox="0 0 520 145" role="img" aria-label="每日最后一次采样"><path d="M20 20H500 M20 74H500 M20 128H500" stroke="#e0e7ef"/>${marks}</svg>
    <div class="line"><small>${new Date(latest-(span-1)*86400000).toISOString().slice(0,10)}</small><small>${esc(days.at(-1).day)}</small></div>`;
}
function monBackups(d,opened){
  const b=d.backup;
  const refs={daily:"日",weekly:"周",version:"版本",protected:"保护"};
  const body=Object.entries(b.groups).map(([k,rows])=>{
    const n=r=>rows.filter(p=>p.refs.includes(r)).length;
    const info=rows.map(p=>`<div>${time(p.at)}　${p.kind==="daily"?"日备":"变更"} · ${monBytes(p.bytes)} · ${p.refs.map(r=>refs[r]).join(" / ")} · 文件核对通过</div>`).join("");
    const issues=d.issues.filter(([code])=>code.startsWith(k+" ")&&!code.endsWith(" size"));
    return tr(monNames[k],rows.length,monBytes(monSum(rows)),`${n("daily")} / 5`,k==="config"?"—":`${n("weekly")} / 3`,["config","publication"].includes(k)?`${n("version")} / 12`:"—",
      time(rows[0]?.at),issues.length?tag("需核查",issues.some(x=>x[1]==="bad")?"bad":"warn"):tag("正常"),
      `<details class="monDetails" data-db="${k}" ${opened.includes(k)?"open":""}><summary>恢复点明细</summary>最早 ${time(rows.at(-1)?.at)} · 最新 ${time(rows[0]?.at)}${info||"暂无有效点"}</details>`);
  }).join("");
  const live=monSum(Object.values(b.groups).flat());
  return monSection("自动备份",`下次日备 ${time(d.tasks["inbox-backup"].next)} · 配置变更${b.pending?"待备份":"无积压"} · 发布配置${b.publicationPending?"待备份":"无积压"} · 自动清理${b.enabled?"已开启":"未开启"}`,
    table("备份对象|有效份数|占用|日点|周点|版本|最近成功|状态|详情",body)+
    (b.groups.publication?'<div class="pad muted">屏幕发布库每天备份，参数、模板、开关和备注变更另存版本。'+(d.previewBackup?'当前为本地隔离演练，其他库为历史样本。':'')+'</div>':'')+
    `<div class="pad muted">预算使用 ${monBytes(b.bytes)} / 8 GiB · 6 GiB 预警　｜　有效点 ${monBytes(live)} · 旧小时点 ${monBytes(b.legacy)} · 整改回退 ${monBytes(b.rollback)} · 写前副本 ${monBytes(b.previous)} · 其他及清单 ${monBytes(b.bytes-live-b.legacy-b.rollback-b.previous)}<br>
    分母为保留上限。同一文件可兼作多个恢复点，占用只计一次。核对依据为备份清单、文件大小及修改时间，不代表已完成恢复演练。错误日志上一组另占 ${monBytes(b.errorCopy)}。</div>`);
}
function monHistory(d){
  const c=d.counts;
  const body=[["events","正式接收明细","14 天 · 25000 条","snapshot"],["actions","管理操作","45 天 · 500 条","sandbox"],
    ["outages","已恢复离线段","90 天 · 每屏 50 段 · 全部 2500 段","sandbox"],["incidents","异常摘要","14 天 · 50 段","sandbox"],
    ["published","发布成功","14 天 · 10000 条","publication"],
    ["publish_errors","发布异常","14 天 · 1000 条","publication"],
    ["publish_actions","发布操作","45 天 · 500 条","publication"]].filter(([k])=>c[k]!==undefined).map(([k,label,rule,scope])=>{
    const job=d.tasks["retain-"+(scope==="publication"?"sandbox":scope)];
    return tr(label,c[k],rule,d.enabled[scope]&&job.active?tag("已开启"):tag("未开启","warn"),time(job.last),d.removed[k]??"—",time(job.next));
  }).join("");
  return monSection("历史数据轮转",`未决发布 ${c.publish_pending??"—"} 条 · 保留未决任务及每屏最后确认结果 · 缺少执行记录时显示 —`,table("类别|当前条数|保留规则|自动清理|最近执行|删除条数|下次计划",body+
    tr("错误请求",`${c.errors} / 上一组 ${c.batch}`,"最近 100 条及上一组 100 条","写入时滚动","—","—","随写入")+
    tr("设备服务商同步",c.sync,"最近 10 条","写入时滚动","—","—","随同步")));
}
function monitorUnavailable(){
  $("stamp").textContent="监控不可用 · 已有数据仅供参考";
  $("stamp").className="tag gray";
  $("top").innerHTML='<section class="pad gray">状态未知，请检查监控采集和管理服务。</section>';
  $("content").classList.add("monOld");
}
function monRelations(d){
  const r=d.relations;
  if(!r)return "";
  const names={binding:"停车场绑定与代次",profile:"屏幕与发布配置",lifecycle:"设备恢复与单屏开关",task:"任务与设备服务商提交、回执",pending:"屏幕占用与未决任务",inventory:"档案与设备服务商设备集合",baseline:"可信状态与同步时间",outages:"离线状态与未恢复区段"};
  const rows=Object.entries(names).map(([k,name])=>{
    const n=r.counts?.[k];
    return tr(name,n==null?"—":n,n==null?tag("待核查","gray"):n?tag(k==="lifecycle"?"旧开关已隔离":"需核查","warn"):tag("通过"));
  }).join("");
  const note=d.localRelations?"本地隔离库 · 随页面刷新":"每 5 分钟 · 只读检查";
  return monSection("跨数据库关联巡检",note+" · "+time(r.at),table("关联项目|差异数量|结果",rows)+
    '<div class="pad muted">备份与配置版本积压见自动备份。仅提示异常，不改写业务数据。</div>');
}
function monPublication(p){
  const [status,level]=({
    running:["运行中",""],disabled:["未启用","gray"],starting:["启动中","gray"],
    unavailable:["发送配置不可用","bad"],halted:["异常停发","bad"],
    stopped:["线程停止","bad"],stale:["心跳超时","bad"]
  })[p.state]||["状态未知","gray"];
  const active=p.state==="running", polling=active||p.state==="halted";
  const label=p.live==null?"未知":p.live?"已开启":"已关闭";
  const auto=p.countsUnavailable&&active&&p.live?tag("统计不可用","gray"):!active?tag(status,level):!p.live?tag("总开关关闭","gray"):
    tag(p.due?"等待推送":p.cooling?"等待 示例发布间隔":"正常待命");
  const query=p.expiryFailed?tag("到期检查异常","bad"):p.overdue?tag("未决任务超时","bad"):p.countsUnavailable&&!p.pollFailed?tag("统计不可用","gray"):p.pollFailed?tag("回执扫描异常","bad"):!polling?tag(status,level):
    p.waiting?tag("等待回执 "+p.waiting+" 条"):p.pending?tag("提交待确认","warn"):p.timeout?tag("今日超时 "+p.timeout+" 条","warn"):tag("无待查任务");
  const rows=tr("屏幕自动发布","持续运行",tag(status,level),time(p.scan),auto,"—")+
    tr("设备服务商发布回执查询","有任务时约 5 秒",polling?tag("运行中"):tag(status,level),time(p.query),query,"—");
  const n=(value,unit)=>value==null?"—":value+" "+unit;
  const note=p.state==="disabled"?"未接入发送服务，保留本地到期检查":p.beat?"线程心跳 "+time(p.beat):status;
  const cards='<div class="cards">'+
    card("发送总开关",tag(label,p.live?"":"gray"),tag(status,level))+
    card("已启用屏幕",n(p.enabled,"台"),"按单屏开关统计")+
    card("等待发布",n(p.due==null?null:p.due+p.cooling,"台"),"含间隔等待 "+n(p.cooling,"台"))+
    card("等待回执",n(p.waiting,"条"),p.overdue?tag("已超过 10 分钟","bad"):"提交待确认 "+n(p.pending==null?null:p.pending-p.waiting,"条"))+
    card("今日成功",n(p.success,"次"),"自动发布及手动测试")+
    card("今日异常",n(p.errors,"次"),"其中回执超时 "+n(p.timeout,"次"))+'</div>';
  return {rows,level,status,summary:'<div id="pubHealth"><div class="line"><h2>屏幕发布运行摘要</h2><small>'+note+
    ' · 今日恢复推送 ' +n(p.recoveryCount,"次")+' · 手动通信记录 '+n(p.debugCount,"条")+'（按发起时间） · 成功和异常按北京时间完成时间统计</small></div><br>'+cards+'</div>'};
}
function monJobResult(k,t,d,result){
  if(t.ok!==true)return result;
  const b=d.backup;
  if(k==="inbox-backup"){
    const names=["inbox","config","status","publication"];
    const covered=names.filter(name=>b.groups[name]?.some(p=>p.kind==="daily"&&
      time(p.at).slice(0,10)===time(t.last).slice(0,10))).length;
    return covered===4?tag("四库日备齐全"):tag("同日日备 "+covered+" / 4 · 待核查","warn");
  }
  if(k==="config-backup"){
    if(b.publicationPending==null)return tag("发布配置待核查","gray");
    const pending=[b.pending&&"停车场",b.publicationPending&&"屏幕"].filter(Boolean);
    return pending.length?tag(pending.join("、")+"配置待备份","warn"):tag("两类配置无积压");
  }
  if(k==="retain-admin"){
    if(!d.enabled.publication)return tag("发布清理未开启","warn");
    const counts=["published","publish_errors","publish_actions"].map(key=>d.removed[key]);
    return counts.every(Number.isInteger)?tag("发布清理 "+counts.reduce((a,b)=>a+b,0)+" 条"):tag("发布清理待核实","gray");
  }
  return result;
}
async function renderMonitor(d){
  const ticket=seq;
  let p={};
  try{
    const response=await fetch("/demo/panels/health",{cache:"no-store",signal:AbortSignal.timeout(3500)});
    if(response.ok)p=await response.json();
  }catch{}
  if(ticket!==seq||view!==7)return;
  const pub=monPublication(p);
  const issues=[...d.issues];
  if(pub.level==="bad"||!p.state||p.state==="unknown")issues.push(["publisher",pub.level]);
  if(p.expiryFailed)issues.push(["pubExpiry","bad"]);
  if(p.countsUnavailable)issues.push(["pubStats","gray"]);
  if(p.pollFailed)issues.push(["receiptScan","bad"]);
  if(p.overdue)issues.push(["receipt","bad"]);
  d={...d,issues};
  const h=d.host,files=Object.entries(d.files),c=d.counts,b=d.backup;
  const open=[...document.querySelectorAll(".monDetails[open]")].map(x=>x.dataset.db);
  const metric=$("monMetric")?.value||"db",span=$("monSpan")?.value||"7";
  const level=d.stale?"gray":["bad","gray","warn"].find(l=>d.issues.some(x=>x[1]===l))||"";
  const label=({bad:"异常",gray:"未知",warn:"存在提醒"})[level]||"正常";
  const pct=(a,b)=>(100*a/b).toFixed(1)+"%";
  const disk=pct(h.used,h.used+h.free);
  $("stamp").textContent=`${d.stale?"采集过期 · ":""}采集 ${time(d.at)} · 每 5 分钟`;
  $("stamp").className=d.stale?"tag gray":"";
  $("top").innerHTML='<div class="cards">'+card("系统健康",tag(label,level),"巡检 "+time(d.checked).slice(11))+
    card("数据库占用",monBytes(files.reduce((a,[,v])=>a+v.total,0)),"含临时日志与共享内存")+
    card("备份预算占用",monBytes(b.bytes),"本机 · 预算 8 GiB")+card("磁盘使用率",disk,"可用 "+monBytes(h.free))+
    card(d.stale?"上次告警":"当前告警",d.issues.length+" 项","按采集结果统计")+'</div>'+
    (level?`<section class="pad monAlerts ${level}">${d.stale?"数据已过期，以下为上次采集结果。 ":""}${d.issues.map(([code])=>monReason(code)).join("　·　")}</section>`:"");
  const bar=(name,val,note)=>`<div class="line"><b>${name}</b><small>${note}　${val}</small></div><meter min="0" max="100" value="${parseFloat(val)}"></meter>`;
  const resources=`<div class="monGrid"><section class="pad"><div class="line"><h2>服务器资源</h2><small>连续运行 ${Math.floor(h.uptime/86400)} 天 ${Math.floor(h.uptime/3600)%24} 小时</small></div><br>`+
    bar("CPU",h.cpu+"%","采集时采样")+bar("内存",pct(h.ram-h.available,h.ram),monBytes(h.ram-h.available)+" / "+monBytes(h.ram))+
    bar("磁盘",disk,monBytes(h.used)+" / "+monBytes(h.disk))+`<small>可用 ${monBytes(h.free)}，使用率按非保留空间计算。</small></section>
    <section class="pad"><div class="line"><h2>存储趋势</h2><div class="tools"><select id="monMetric" aria-label="趋势指标">${Object.entries({db:"数据库合计",disk:"磁盘可用",backup:"备份占用",...monNames}).map(([k,v])=>`<option value="${k}">${v}</option>`).join("")}</select><select id="monSpan" aria-label="趋势范围"><option value="7">7 天</option><option value="30">30 天</option></select></div></div><div id="monChart"></div></section></div>`;
  const storage=monSection("数据库存储","主文件按长度统计 · 预警沿用巡检口径 · 变化量对比约 24 小时前",table("数据库|主文件|日志及共享内存|合计|24 小时变化|预警值|状态",files.map(([k,v])=>tr(monNames[k],monBytes(v.main),monBytes(v.extra),monBytes(v.total),(v.delta>0?"+":"")+monBytes(v.delta),monBytes(v.limit),
    !v.limit?tag("未设阈值","gray"):d.issues.some(([x])=>x===k+" size")?tag("预警","warn"):tag("正常"))).join("")));
  const tasks=monSection("后台服务与定时任务","发布与回执共用线程 · 分别显示最近扫描和实际查询时间 · 其他常驻服务显示启动时间",table("服务|周期|进程或调度|启动或最近执行|执行结果|下次计划",Object.entries(d.tasks).map(([k,t])=>{
    let result=t.ok==null?"—":t.ok?tag("成功"):tag("失败","bad");
    if(k==="ingress-watch"&&t.ok===false)result=tag("巡检未通过",d.issues.some(([x])=>x===k)?"bad":"warn");
    if(k==="runtime-monitor")result=tag("已采集");
    if(k==="screen-status")result=c.ok?tag("成功"):tag("同步异常","bad");
    result=monJobResult(k,t,d,result);
    const running=monTasks[k][1]==="持续运行"||k==="screen-status";
    return (k==="screen-status"?pub.rows:"")+tr(...monTasks[k],t.active?tag(running?"运行中":"已调度"):tag("停止","bad"),time(k==="screen-status"?c.attempt:k==="runtime-monitor"?d.at:t.last),result,t.next?time(t.next):running?"—":"按周期");
  }).join("")));
  $("content").classList.toggle("monOld",d.stale);
  $("content").innerHTML=resources+pub.summary+tasks+monRelations(d)+storage+monBackups(d,open)+monHistory(d);
  $("monMetric").value=metric;
  $("monSpan").value=span;
  const draw=()=>{$("monChart").innerHTML=monGraph(d.days,$("monMetric").value,Number($("monSpan").value))};
  $("monMetric").onchange=$("monSpan").onchange=draw;
  draw();
}
