const $=s=>document.querySelector(s)
const token=location.hash.slice(1)||sessionStorage.getItem('agentboard')
if(token)sessionStorage.setItem('agentboard',token)
history.replaceState(null,'','/')
let s,selected,view=0,filter='',timer
const e=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const paths=['M3 4h7v7H3z M14 4h7v4h-7z M3 15h7v5H3z M14 12h7v8h-7z','M3 4h18v16H3z M3 6l9 7 9-7','M5 3h14v18H5z M8 8h8 M8 12h5 M9 16l2 2 5-5','M3 20h18 M5 16V9 M12 16V4 M19 16v-5','M3 7l9-4 9 4v12H3z M8 11h8 M8 15h5']
const icon=i=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[i]}"/></svg>`
const btn=(label,action,id='',cls='')=>`<button type="button" class="${cls}" data-op="${action}" data-id="${e(id)}">${e(label)}</button>`
const money=x=>Number.isSafeInteger(x)?'¥'+(x/1e6).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6}):'未知'
const limitText=x=>x===null?'未设':money(x)
const date=n=>new Date(n*1000).toLocaleString('zh-CN',{hour12:false})
const notice=x=>{clearTimeout(timer);$('#toast').textContent=x;$('#toast').hidden=false;timer=setTimeout(()=>$('#toast').hidden=true,4000)}
const current=()=>s.tasks[selected]
async function api(path,body){
 const res=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
 const r=await res.json()
 if(!res.ok){
  const error=Error(r.error)
  error.expired=res.status===409&&(path.startsWith('board')||body?.action==='heartbeat')
  throw error
 }
 return r
}
const send=(action,data={})=>api('cmd',{action,data,rid:crypto.randomUUID()})
async function refresh(force=false){
 applySnapshot(await api('board'),force)
}

const empty=(title,sub='',extra='')=>`<div class="empty">${icon(4)}<h2>${title}</h2><p>${sub}</p>${extra}</div>`
const inputs=(label,k,placeholder='',value='',type='text')=>`<label>${label}<input required name="${k}" type="${type}" placeholder="${e(placeholder)}" value="${e(value)}"></label>`
const area=(label,key='body')=>`<label>${label}<textarea name="${key}" required maxlength="4000"></textarea></label>`
const select=(label,key,items)=>`<label>${label}<select name="${key}">${items.map(([k,v])=>`<option value="${e(k)}">${e(v)}</option>`).join('')}</select></label>`
const options=ids=>[...ids].filter(id=>!s.members[id]?.deleted).sort((a,b)=>Number(b===s.me)-Number(a===s.me)).map(id=>[id,id==='owner'?(s.me==='owner'?'我 · 项目负责人':'项目负责人'):id])
function dialog(title,html,save){
 $('#form').innerHTML=`<h2>${e(title)}</h2>${html}<p class="bad" id="problem"></p><div class="actions">${btn('取消','close')}<button class="primary">确认</button></div>`
 $('#form').onsubmit=async ev=>{
   ev.preventDefault()
   const b=ev.submitter;b.disabled=true
   const previous=selected
   try{await save(Object.fromEntries(new FormData(ev.target)));$('#modal').close();await refresh(previous!==selected)}
   catch(ex){$('#problem').textContent=ex.message}
   finally{b.disabled=false}
 }
 $('#modal').showModal()
}
function compose(t,reply){
 dialog(reply?'回复留言':'发送定向留言',select('收件人','to',options(reply?[reply.sender===s.me?reply.to:reply.sender]:t.members))+area('内容')+'<label class="check"><input type="checkbox" name="question">交给收件人处理并标记解决</label>',
   x=>send('post',{...x,task:t.id,reply:reply?.id}))
}
const can=right=>owner()||s.maintenance?.includes(right)
const available=()=>Object.keys(s.members).filter(id=>s.members[id].active!==false)
function create(phase=false,parent=''){
 const choices=items=>[['','无'],...items.map(t=>[t.id,(t.code||t.id)+' '+t.title])]
 const people=options(available())
 const heading=phase?'新建阶段卡':parent?'新建阶段内任务':'新建任务'
 const fields=inputs(phase?'阶段名称':'任务名称','title',phase?'例如 本机调试':'例如 核对接口单位')+area('验收条件','criteria')
 const parents=tasks().filter(t=>!ended(t)&&!['待审查','待验收'].includes(t.state)&&(owner()||t.phase))
 const relation=phase?'':parent?`<p>所属阶段　${e(s.tasks[parent].code)} · ${e(s.tasks[parent].title)}</p>`:select('父任务或阶段','parent',choices(parents))
 if(!owner())return dialog(heading,fields+relation+select('执行者','executor',people)+'<small>由负责人决定和复核，你将作为任务成员跟进。</small>',async x=>{
  const r=await send('create',{phase,title:x.title,criteria:x.criteria,parent:parent||x.parent||null,executors:[x.executor]})
  selected=r.task;view=phase?6:0;drawer=false;filter=''
 })
 const alternates=people.length>1?`<details><summary>可接手的执行者</summary>
  ${people.map(([key,label])=>`<label class="check"><input type="checkbox" name="alternates" value="${e(key)}">${e(label)}</label>`).join('')}
  <small>所选身份将成为任务成员。节点访问文件仍须由管理员另行授权。</small></details>`:''
 dialog(heading,fields+relation+'<div id="writeScope"></div>'+select('前置任务','dep',choices(tasks()))+
 inputs('预计工时（分钟）','minutes','','20','number')+alternates+
 `<details><summary>绩效分组</summary>${inputs('任务类型','type','','未知')}${inputs('难度','difficulty','','未知')}${inputs('资源条件','conditions','','未知')}</details>`+
 `<details><summary>执行与复核</summary>${select('执行者','executor',people)}${select('决定者','decider',people)}${select('复核者','reviewer',people)}<label class="check"><input type="checkbox" name="independent">必须由不同身份复核</label><small>单人模式允许自检。强制复核缺人时，任务会进入等待。</small></details>
 <details><summary>文本协作区（可选）</summary><label>新增资源名，多个用逗号分开<input name="resources" placeholder="例如 接口说明，验收记录"></label><small>需启用独立复核。将分支执行者加入本卡成员，随后在子卡勾选可写资源。</small></details>`,
 async x=>{
   const resources=Object.fromEntries(splitNames(x.resources).map(name=>[name,'text']))
   const out=await send('create',{...x,phase,parent:parent||x.parent||null,resources,writes:new FormData($('#form')).getAll('writes'),executors:[...new Set([x.executor,...new FormData($('#form')).getAll('alternates')])],independent:!!x.independent,depends:x.dep?[x.dep]:[],
     jobs:[{job:'J1',minutes:Number(x.minutes),write:'默认工作区',after:[]}]})
   selected=out.task;view=phase?6:0;drawer=false;filter=''
 })
 const field=$('#form [name=parent]')
 function update(){
  const resources=s.workspaces?.[parent||field?.value]||{}
  $('#writeScope').innerHTML=Object.keys(resources).map(k=>`<label class="check"><input type="checkbox" name="writes" value="${e(k)}">写入 ${e(k)} · ${resources[k].kind==='text'?'文本':'独占'}</label>`).join('')
 }
 field?.addEventListener('change',update);update()
}


const nav=['任务工作台','留言板','收件箱','决定与知识','费用与派发']
const phases=['待认领','执行中','待审查','待验收','已完成']
const receipts=['入库','送达','处理','确认']
const ops={claim:'认领任务',review:'审查通过',accept:'验收完成',return:'退回',reopen:'重新评估',block:'阻塞',cancel:'取消任务',submit:'提交审查',progress:'更新进度',file:'登记文件',propose:'提出方案',override:'改选方式',post:'留言',receipt:'回执',create:'新建任务',resolve:'解决问题',approve:'批准',reject:'驳回',pause:'派发开关',limit:'设置限额'}
Object.assign(ops,{enqueue:'加入后台队列',handoff:'撤权并交接'})
const pending=['待审查','待验收','待裁决','待确认','待核账']
const owner=()=>s.me==='owner'
const ended=t=>['已取消','已完成'].includes(t.state)
const paused=t=>owner()?s.paused||t.paused:!t.work_enabled
const unresolved=m=>m.assignee&&!m.resolved
const validStage=m=>Number.isInteger(m.stage)&&m.stage>=0&&m.stage<receipts.length
const stageText=m=>validStage(m)?receipts[m.stage]:'未知'
const unread=m=>m.to===s.me&&validStage(m)&&m.stage<3
const tasks=()=>Object.values(s.tasks)
const related=(a,t)=>a.filter(x=>x.task===t.id)
const pad=x=>String(x).padStart(2,'0')
function stamp(at,day=true){
 const d=new Date(at*1000)
 return (day?`${pad(d.getMonth()+1)}-${pad(d.getDate())} `:'')+`${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const badge=x=>{
 const [shape,tone]=({
  '待审查':['◆','amber'],'待验收':['◆','amber'],'待裁决':['◇','amber'],'提案':['◇','amber'],'待确认':['●','blue'],
  '已阻塞':['■','red'],'退回':['↩','red'],'待核账':['■','red'],'拒绝':['×','red'],'已替换':['!','red'],'缺失或越界':['!','red'],
  '等待处理':['◇','amber'],'执行中':['●','blue'],'在途':['●','blue'],'已发送':['●','blue'],'已暂停':['Ⅱ','amber'],'已核销':['↩','green'],
  '已完成':['✓','green'],'一致':['✓','green'],'生效':['✓','green'],'已结算':['✓','green'],'通过':['✓','green'],'已解决':['✓','green']
 })[x]||['○','neutral']
 return `<span class="badge ${tone}"><i>${shape}</i>${e(x)}</span>`
}
function dropdown(id,label,items,value){
 return `<select id="${id}" aria-label="${label}">${items.map(([k,v])=>`<option value="${e(k)}" ${String(k)===String(value)?'selected':''}>${e(v)}</option>`).join('')}</select>`
}
let drawer=false,menu=false,online=true,inboxId,focused,order='priority',chart
const filters={actor:'',task:'',thread:'',open:false,window:'45'}

// 金额始终用服务返回的整数微元计算。待核账没有可采信的实际金额。
function ledger(t){
 const calls=t?related(s.calls,t):s.calls, cap=(t||s).cap
 const sum=(status,field)=>calls.reduce((n,c)=>status.includes(c.status)?n+(c[field]??NaN):n,0)
 const paid=sum(['已结算'],'actual'),flight=sum(['在途','已发送'],'bound')
 const uncertain=calls.filter(c=>c.status==='待核账').length
 const rest=cap==null||s.calls.some(c=>c.status==='待核账')?'未知':money(cap-paid-flight)
 return {cap,paid,flight,uncertain,rest}
}
const myChecks=()=>owner()?s.calls.filter(c=>c.status==='待核账').map(c=>c.task):s.reconciliation_tasks
const limited='额度未知（未授权）'
function budget(t){
 if(!owner())return `<small>${limited}${t&&myChecks().includes(t.id)?' · ■ 本人待核账':''}</small>`
 const {paid,flight,uncertain,rest,cap}=ledger(t)
 const width=n=>cap?Math.min(100,100*n/cap):0
 const meter=rest!=='未知'&&cap>0?`<div class="meter"><i style="width:${width(paid)}%"></i><i style="width:${width(flight)}%"></i></div>`:''
 return `<div class="amount">余 ${rest} <small>${t?'任务':'项目'}限额 ${limitText(cap)}</small></div>
 ${meter}
 <small>已结算 ${money(paid)} · 在途上界 ${money(flight)} · 待核账 ${uncertain?uncertain+' 笔，金额未知':'0 笔'}</small>`
}
function financeButtons(t){
 return owner()?btn('设置限额','limit',t?.id)+btn((t||s).paused?'恢复派发':'暂停派发','pause',t?.id):''
}
function costs(){
 if(!owner())return `<section class="page"><h1>费用与派发</h1><p>${limited}。仅显示本人待核账任务，金额及调用明细仅负责人可见。</p>
 ${myChecks().map(id=>btn(id+' · 待核账','pick',id)).join('')||'<small>本人暂无待核账任务</small>'}</section>`
 const state=s.paused?'已暂停':myChecks().length?'待核账':s.calls.some(c=>['在途','已发送'].includes(c.status))?'在途':'未暂停'
 return `<section class="page"><div class="row"><h1>费用与派发</h1>${badge(state)}<div class="actions push">${financeButtons()}</div></div>
 <div class="summary">${budget()}<p class="muted">受管任务按项目、任务和共享组的剩余额度预留。费用未知或待核账时停止新增派发。普通调用仍串行执行。</p></div>
 <h2>调用记录</h2>${[...s.calls].reverse().map(c=>`<div class="call"><div>${btn(c.task,'pick',c.task,'link')} · ${e(c.actor)}</div>
 <span>${c.ticket?'估算 '+money(c.estimate)+' / ':''}上界 ${money(c.bound)} / 实际 ${['拒绝','已核销'].includes(c.status)?'未发送':['在途','已发送'].includes(c.status)?'未结算':c.status==='已结算'?money(c.actual):'未知'}</span>
 <div>${badge(c.status==='已发送'?'在途':c.status)} ${e(c.reason||(c.status==='已发送'?'已发送':''))}</div></div>`).join('')||empty('暂无调用记录')}</section>`
}

const canDecide=t=>t?.decider===s.me&&!ended(t)&&!paused(t)&&!['待审查','待验收'].includes(t.state)
function effective(t){
 while(t&&!t.current&&t.inherit!==false)t=s.tasks[t.parent]
 return s.decisions.find(d=>d.id===t?.current)
}
function proposals(t){
 const items=t?related(s.proposals,t):s.proposals
 return [...items].reverse().map(p=>{
  const task=s.tasks[p.task],d=s.decisions.find(x=>x.proposal===p.id)
  return `<div class="entry"><div class="row"><b>${e(p.task)} · ${d?`${e(d.id)} / v${d.version}`:'提案 #'+p.id}</b>
  ${badge(d?(task.current===d.id?'生效':'已替代'):p.status)}</div>
  <p>${e(p.body)}</p><small>提出 ${e(p.by)} ${p.signature?' · 裁决 '+e(p.signature.id)+' · '+date(p.signature.at):''}</small>
  ${d?`<p class="muted">知识 #${s.knowledge.find(k=>k.source===d.id)?.id??'未知'} · 适用 ${e(d.task)} · 成果 ${s.files.filter(f=>f.decision===d.id).map(f=>e(f.path)).join('、')||'尚未登记'}</p>`:''}
  <div class="actions">${p.status==='提案'&&canDecide(task)?btn('批准','approve',p.id,'primary')+btn('驳回','reject',p.id):''}${!t?btn('查看任务','pick',p.task):''}</div></div>`
 }).join('')||empty('等待提案','在任务中提出方案，经指定决定者批准后同步到知识库。')
}
function groups(items){
 const threads=new Map()
 for(const m of items){
  if(!threads.has(m.thread))threads.set(m.thread,[])
  threads.get(m.thread).push(m)
 }
 return [...threads.values()].sort((a,b)=>b.at(-1).id-a.at(-1).id)
}
function conversation(ms,highlight){
 const m=ms[0],people=new Set(ms.flatMap(x=>[x.sender,x.to]))
 return `<section class="thread"><div class="row"><h2>线程 ${m.thread}${view?' · '+e(m.task):''}</h2>
 <small>${people.size} 人 · ${ms.filter(unresolved).length} 个未解决问题</small>
 ${view?btn('在任务中打开','pick',m.task,'link push'):''}</div>
 ${ms.map(x=>`<article data-msg="${x.id}" class="${unresolved(x)?'issue ':''}${highlight===x.id?'marked':''}">
 <div class="row"><b>${e(x.sender)} → ${e(x.to)}</b><small title="${date(x.at)}">${stamp(x.at)} · #${x.id}${x.reply?' ↳ #'+x.reply:''}</small>
 ${x.assignee?x.resolved?badge('已解决'):`<small class="amber">◆ 待 ${e(x.assignee)} 解决</small>`:''}</div>
 <p>${e(x.body)}</p><div class="row"><span class="receipt" title="入库 → 送达 → 处理 → 确认">回执 ${receipts.map((r,i)=>`<i class="${validStage(x)&&i<=x.stage?'filled':''}" title="${r}"></i>`).join('')} ${stageText(x)}</span>
 <div class="actions push">${btn('回复','reply',x.id,'link')}
 ${x.to===s.me&&x.assignee===s.me&&!x.resolved&&validStage(x)&&x.stage>=2?btn('解决问题','resolve',x.id):''}
 ${unread(x)?btn(['确认送达','标为已处理','确认已读'][x.stage],'receipt',x.id,'primary'):''}</div></div></article>`).join('')}</section>`
}
function inbox(){
 const threads=groups(s.messages).filter(ms=>ms.some(m=>m.to===s.me))
 const active=threads.find(ms=>ms[0].thread===inboxId)||threads.find(ms=>ms.some(unread))||threads[0]
 inboxId=active?.[0].thread
 return `<div class="bar"><h1>收件箱</h1><small>待处理 ${s.messages.filter(x=>unread(x)||x.assignee===s.me&&!x.resolved).length}</small><small class="push">连续已读至 #${s.cursor}</small></div>
 ${active?`<div class="inbox"><aside>${threads.map(ms=>{
  const m=ms.filter(x=>x.to===s.me).at(-1),n=ms.filter(unresolved).length
  return `<button class="task ${ms===active?'active':''}" data-op="inbox" data-id="${m.thread}"><small>${e(m.task)} · 线程 ${m.thread}</small><b>${e(m.sender)}</b>
  <small class="${ms.some(unread)||n?'amber':''}">${ms.some(unread)?'○ 待确认':'● 已确认'}${n?' · '+n+' 未解决':''}</small></button>`
 }).join('')}</aside><section class="detail">${conversation(active)}</section></div>`:empty('暂无来信','发给你的留言会按线程显示在这里。')}`
}

function contributors(t){
 return t.contributors.concat(tasks().filter(x=>x.parent===t.id).flatMap(contributors))
}
function reviewState(t){
 const people=contributors(t),reviewer=s.members[t.reviewer]
 const signed=t.signatures.findLast(x=>x.frozen===t.frozen&&x.version===t.version)
 if(!t.independent)return {ok:true,text:'允许自检，未要求独立复核'}
 if(signed?.independent)return {ok:true,text:'身份不同，已通过独立复核资格校验'}
 if(!people.length)return {ok:true,text:'要求独立复核，待核对执行身份'}
 if(people.some(p=>p.id===t.reviewer))return {ok:false,text:'复核者参与执行，不满足独立要求'}
 if(t.extra.includes('不同型号')&&people.some(p=>!p.model||!reviewer.model||p.model===reviewer.model))
  return {ok:false,text:'身份不同，未满足不同型号要求'}
 return {ok:true,text:(owner()?'身份不同':'仅可见贡献者身份不同')+'，待签署校验'+(t.extra.length?' · '+t.extra.join('、'):'')}
}
function actions(t){
 const controls=[],more=[],st=t.state
 const active=t.holder===s.me&&t.lease>Date.now()/1000&&st==='执行中'
 const canSign=t.reviewer===s.me&&reviewState(t).ok
 const before=t.depends.filter(i=>s.tasks[i]?.state!=='已完成')
 const questions=related(s.messages,t).some(unresolved)
 let note=st==='执行中'&&t.lease<=Date.now()/1000?'执行权已过期，请负责人重新评估':''
 if(!ended(t)){
  if(!paused(t)){
   if(owner()&&t.needs&&['待认领','等待处理'].includes(st)&&!s.queue?.some(q=>q.task===t.id&&q.status==='排队'))controls.push('enqueue')
   if(st==='待认领'){
    if(t.notices?.[s.me])note='请在收件箱确认变更通知 #'+t.notices[s.me]
    else if(before.length)note='等待前置任务 '+before.join('、')
    else if(t.needs)note='由受信调度程序分配'
    else if(t.executors.includes(s.me)&&(!t.independent||s.me!==t.reviewer))controls.push('claim')
    if(owner())more.push('override')
   }
   if(active){
    if(!tasks().some(x=>x.parent===t.id&&x.state!=='已完成'))controls.push('submit')
    else note='子任务尚未全部验收'
    more.push('progress','file')
   }
   if(['待审查','待验收'].includes(st)&&canSign){
    if(t.notices?.[s.me])note='请在收件箱确认变更通知 #'+t.notices[s.me]
    else if(questions)note='仍有未解决问题，解决后可签署'
    else controls.push(st==='待审查'?'review':'accept')
    controls.push('return')
   }
   if(owner()&&t.needs&&st==='执行中')more.push('handoff')
   else if(owner()&&!s.exchanges?.[t.id]&&['退回','已阻塞','等待处理','执行中'].includes(st))
    (st==='执行中'?more:controls).push('reopen')
   more.push('propose')
  }else note=owner()?'派发已暂停':'当前不可推进任务'
  if(active)more.push('block')
  if(owner()&&paused(t)&&t.needs&&st==='执行中')more.push('handoff')
  if(owner())more.push('cancel')
 }
 if(!controls.length&&more.length&&more[0]==='progress')controls.push(more.shift())
 const retry=owner()&&s.exchanges?.[t.id]&&st==='退回'&&!paused(t)
 return `${note?`<p class="amber">◇ ${e(note)}</p>`:''}<div class="actions">
 ${retry?btn('修改并重交','retryExchange',t.id,'primary'):''}
 ${controls.map((v,i)=>btn(ops[v],v,'',i?'':'primary')).join('')}
 ${more.length?`<details class="more"><summary>更多</summary><div>${more.map(v=>btn(ops[v],v,'',v==='cancel'?'red':'')).join('')}</div></details>`:''}</div>`
}
function evidence(t){
 const d=effective(t),files=related(s.files,t),review=reviewState(t)
 return `<section><h2>当前生效决定</h2>
 ${d?`<b>${e(d.id)} · v${d.version}</b> ${badge('生效')}<p>${e(d.body)}</p>
 <small>裁决 ${e(d.signer.id)} · ${stamp(d.signer.at)}${d.replaces?' · 替代 '+e(d.replaces):''}${d.task!==t.id?' · 来自 '+e(d.task):''}</small>`:'<small>暂无生效决定</small>'}
 <details><summary>提案与历史决定 · ${related(s.proposals,t).length}</summary>${proposals(t)}</details></section>
 <section><h2>版本与签署</h2><b>v${t.version}</b> ${t.frozen?`冻结 <code title="${e(t.frozen)}">${e(t.frozen.slice(0,8))}</code>`:'未冻结'}
 <p>复核 ${e(t.reviewer||'未知')} · ${e(ops[t.signatures.findLast(x=>x.frozen===t.frozen&&x.version===t.version)?.action]||'尚未签署')}</p>
 <small class="${review.ok?'':'red'}">${e(review.text)}</small>
 <details><summary>复核依据与签署记录</summary><p>${e(t.basis)}</p>${t.frozen?`<code>${e(t.frozen)}</code>`:''}
 ${t.signatures.map(x=>`<p>v${x.version} · ${e(x.id)} · ${e(ops[x.action])} · ${stamp(x.at)}<br>${e(x.reason)}</p>`).join('')}</details></section>
 ${exchangeEvidence(t)}
 ${dispatchEvidence(t)}
 ${integrationEvidence(t)}
 <section><h2>成果文件 <small>${files.length}</small></h2>${files.map(f=>`<div class="entry"><b>${e(f.path)} · v${f.version}</b>
 ${f.obsolete?`<p class="amber">◇ 已过期 · ${e(f.obsolete)} 需复查</p>`:''}
 <p class="muted">${e(f.author)} · ${e(f.decision||'无决定')} · ${e(f.source)}</p>
 ${badge(f.integrity)} <code title="${e(f.sha256)}">sha ${e(f.sha256.slice(0,8))}</code>
 ${f.integrity!=='一致'?'<small class="red">需核查并重新登记</small>':''}</div>`).join('')||'<small>暂无登记</small>'}</section>
 <section><h2>额度 ${t.paused?badge('已暂停'):''}</h2>${budget(t)}
 ${owner()&&t.cap==null?`<p class="muted">项目剩余 ${ledger().rest}</p>`:''}
 <div class="actions">${financeButtons(t)}${btn(owner()?'调用记录':'本人待核账','view',4,'link')}</div></section>`
}
function dispatchEvidence(t){
 if(!t.needs)return ''
 const q=s.queue?.findLast(x=>x.task===t.id),p=t.checkpoints?.at(-1)
 const outputs=[...(t.team_results||[]),...(p?.results||[]),...(p?.resolved||[])]
 return `<section><h2>调度与接力</h2><p>${e(t.mode)} · 代次 ${t.epoch} · ${e(t.holder||'暂无执行者')}</p>
 ${q?`<p>${e(q.status)} · ${e(q.level)} ${e(q.reason)}</p>
 ${(q.candidates||[]).map(x=>`<small class="entry">${e(x.actor)} · ${e(x.reason||x.model)} ${e(x.group)}</small>`).join('')}`:''}
 ${p?`<p>检查点 · ${e(p.progress)}</p><small>下一步 · ${e(p.next)}</small>`:''}
 ${[...new Map(outputs.map(x=>[x.id,x])).values()].map(x=>`<p class="entry">${e(x.actor)} · ${e(x.jobs?.join('、'))} · ${e(x.outcome||x.status)}
 <br>${e(x.output||'未取得输出')}${x.submission?`<br>分工稿 · ${e(x.submission)}`:''}
 ${x.checkpoint?`<br>进度 · ${e(x.checkpoint.progress)}，下一步 · ${e(x.checkpoint.next)}`:''}</p>`).join('')}</section>`
}
function integrationEvidence(t){
 const space=s.workspaces?.[t.id]
 if(!space)return ''
 return `<section><h2>集成清单</h2>${Object.entries(space).map(([name,r])=>{
  const head=r.versions.at(-1),open=r.conflicts.filter(c=>!c.merged&&!c.obsolete).length
  return `<div class="entry"><b>${e(name)}</b> · ${r.kind==='exclusive'?'独占':'文本'}
  <p>${head?`v${head.version} · ${e(head.task)} · <code title="${e(head.sha256)}">${e(head.sha256.slice(0,8))}</code>`:'尚未合并'}</p>
  ${head?.obsolete?'<p class="amber">◇ 已过期</p>':''}${open?`<p class="red">◇ ${open} 项冲突待重验</p>`:''}</div>`
 }).join('')}</section>`
}
function detail(t){
 const idx=phases.indexOf(t.state),step=idx>=0?idx:t.state==='退回'?2:t.state==='已阻塞'?1:-1
 const threads=groups(related(s.messages,t))
 const children=tasks().filter(x=>x.parent===t.id)
 const plan=t.plan,d=effective(t)
 return `<section class="detail">
 <div class="row"><small>${t.code?e(t.code)+' · ':''}${e(t.id)}　·　创建 ${stamp(t.created)}</small><span class="push">${badge(t.state)}</span></div>
 <h1>${e(t.title)}</h1>
 <div class="track">${phases.map((x,i)=>`<div class="${i<step?'past':i===step?'now':''}" ${i===step?'aria-current="step"':''}><i></i>${x}</div>`).join('')}</div>
 <small>执行 ${e(t.holder||t.executors.join('、'))}　·　决定 ${e(t.decider)}　·　复核 ${e(t.reviewer)}${t.independent?'（独立）':''}</small>
 ${t.reason||t.state==='等待处理'?`<p class="red">${e(t.state)} · ${e(t.reason||plan.candidates.flatMap(c=>c.reasons).join('，')||'原因未知')}</p>`:''}
 <details class="compact" id="compact"><summary>证据　${d?e(d.id)+' · v'+d.version:'暂无生效决定'}　${owner()?'余 '+ledger(t.cap==null?null:t).rest:limited}</summary></details>
 <blockquote><small>验收条件</small><p>${e(t.criteria)}</p></blockquote>
 ${t.submission?`<p><small>提交内容　</small>${e(t.submission)}</p>`:''}
 ${t.progress&&!['尚未开始','已认领','已冻结'].includes(t.progress)?`<p>进度 · ${e(t.progress)}</p>`:''}
 ${t.parent?'父任务 '+btn(t.parent,'pick',t.parent,'link'):''}
 ${t.depends.length?' 前置 '+t.depends.map(k=>btn(k,'pick',k,'link')).join(''):''}
 ${children.map(x=>`<p>子任务 ${btn(x.title,'pick',x.id,'link')} ${badge(x.state)}</p>`).join('')}
 <details class="history"><summary>协作建议 · ${e(plan.mode)}　预计 ${plan.minutes??'未知'} 分钟　/　执行记录</summary>
 <p>M07-1.0 · 当前 ${e(t.mode)} · ${e(t.progress)}</p>
 ${plan.missing?.length?`<p>待补条件 · ${e(plan.missing.join('、'))}</p>`:''}
 ${plan.reevaluate_on?.length?`<p>重新评估 · ${e(plan.reevaluate_on.join('、'))}</p>`:''}
 ${plan.candidates.map(x=>`<p>${e(x.mode)}　${x.minutes??'未知'} 分钟 · ${x.cost??'未知'} 点　${e(x.reasons.join('，')||'推荐')}</p>`).join('')}
 ${related(s.events,t).reverse().map(x=>`<div class="entry"><small>#${x.seq} · ${date(x.at)} · ${e(x.actor)}</small> ${e(ops[x.action]||x.action)}　${e(x.detail.reason||x.detail.result.state||x.detail.result.stage)}</div>`).join('')}</details>
 ${actions(t)}${editorTools(t)}
 <div class="discussion row"><h2>讨论 <small>${threads.length} 个线程</small></h2>${btn('＋ 写留言','post','','push')}</div>
 ${threads.map(ms=>conversation(ms)).join('')||'<p class="muted">还没有留言。</p>'}
 </section><aside class="evidence">${evidence(t)}</aside>`
}
function queues(){
 const map=new Map(pending.map(k=>[k,[]]))
 for(const t of tasks())if(t.reviewer===s.me&&!paused(t)&&pending.slice(0,2).includes(t.state))map.get(t.state).push(t.id)
 for(const p of s.proposals)if(p.status==='提案'&&canDecide(s.tasks[p.task]))map.get('待裁决').push(p.task)
 for(const m of s.messages)if(unread(m))map.get('待确认').push(m.task)
 map.set('待核账',myChecks())
 return map
}
function taskRow(t){
 const sub=t.reason||[t.depends.length?'前置 '+t.depends.join('、'):'',t.frozen?'冻结 v'+t.version:'',t.independent?'独立复核':'',t.holder||t.executors.join('、')].filter(Boolean).join(' · ')
 return `<button class="task ${selected===t.id?'active':''}" data-state="${e(t.state)}" data-op="pick" data-id="${e(t.id)}">
 <b><code>${e(t.code||t.id)}</code> ${e(t.title)}</b><span>${badge(t.state)} <small>${e(sub)}</small></span></button>`
}
function workspace(q){
 const all=tasks().reverse(),rank=new Set([...q.values()].flat())
 const list=all.filter(t=>!filter||(q.has(filter)?q.get(filter).includes(t.id):t.state===filter))
 if(order==='priority')list.sort((a,b)=>Number(rank.has(b.id))-Number(rank.has(a.id)))
 const active=list.filter(t=>!ended(t)),done=list.filter(ended)
 if(!list.some(t=>t.id===selected))selected=active[0]?.id||(filter?done[0]?.id:undefined)
 const add=can('create')?btn('＋ 新建任务','create'):''
 return `<div class="bar queue"><h2>待处理</h2>
 ${pending.map(k=>`<button data-op="filter" data-id="${k}" aria-pressed="${filter===k}">${badge(k).replace('</span>',` ${q.get(k).length}</span>`)}</button>`).join('')}
 <button class="push link" data-op="view" data-id="4">${owner()?`额度　余 ${ledger().rest} / 限 ${limitText(s.cap)}`:limited}</button></div>
 <div class="mobile bar">${btn('☰ 任务列表 · '+list.length,'drawer')}${btn('阶段总览','view',6,'link')}${filter?btn(filter+' ×','filter',filter,'link'):''}<div class="push">${add}</div></div>
 <div class="layout ${drawer?'show':''}">${drawer?btn('关闭任务列表','drawer','','scrim'):''}
 <aside class="list"><div class="row"><h2>任务 <small>${list.length}</small></h2>${btn('阶段总览','view',6,'link')}<div class="push">${add}</div></div>
 <div class="row">${dropdown('filter','按状态筛选',[['','所有状态'],...[...new Set([...pending,...all.map(t=>t.state)])].map(k=>[k,k])],filter)}
 ${dropdown('order','排序',[['priority','需处理优先'],['new','最新优先']],order)}</div>
 ${active.map(taskRow).join('')}${done.length?`<details class="pastTasks" ${filter||ended(current()||{})?'open':''}><summary>已结束 · ${done.length}</summary>${done.map(taskRow).join('')}</details>`:''}</aside>
 ${current()?detail(current()):`<section class="blank">${filter?empty('没有符合条件的任务','',btn('清除筛选','filter')):empty(all.length?'当前任务已结束':'暂无任务',all.length?'展开已结束列表查看历史记录。':'填写目标与验收条件，开始协作。',owner()?btn('＋ 新建任务','create','','primary'):'')}</section>`}</div>`
}

// 时间轴和实时流共享消息 id。筛选只改变视窗，选中的线程仍展示可见全文。
function board(){
 const end=Date.now()/1000
 const items=s.messages.filter(m=>
  (!filters.actor||[m.sender,m.to].includes(filters.actor))&&
  (!filters.task||m.task===filters.task)&&(!filters.thread||String(m.thread)===filters.thread)&&
  (!filters.open||unresolved(m))&&(!filters.window||m.at>=end-60*Number(filters.window)))
 if(!items.some(m=>m.id===focused))focused=items.findLast(unresolved)?.id??items.at(-1)?.id
 const choose=(key,label,choices)=>dropdown(key,label,[['',label+' · 全部'],...choices],filters[key])
 const members=Object.entries(s.members).filter(([id,m])=>!m.deleted||items.some(x=>x.sender===id||x.to===id)).sort(([a],[b])=>Number(b==='owner')-Number(a==='owner'))
 chart={items,end,lanes:new Map(members.map(([id],i)=>[id,i])),canvas:items.length>500}
 return `<div class="bar filters"><h1>留言板</h1>
 ${choose('actor','身份',members.map(([k])=>[k,k]))}
 ${choose('task','任务',tasks().map(t=>[t.id,t.id+' · '+t.title]))}
 ${choose('thread','线程',groups(s.messages).map(ms=>[ms[0].thread,'线程 '+ms[0].thread]))}
 <button class="toggle" data-op="open" aria-pressed="${filters.open}">仅未解决</button>
 ${dropdown('window','时间范围',[['45','近 45 分钟'],['','全部时间']],filters.window)}
 <small class="push">${items.length} 条 · ${items.filter(unresolved).length} 未解决</small></div>
 <div class="board"><section class="timeline"><div class="row"><h2>泳道时间轴</h2><small id="hint">点箭头查看线程</small></div>
 <div class="plot"><div class="lanes">${members.map(([k,m])=>`<div><b>${e(k)}</b><small>${e(k==='owner'?'项目负责人':m.kind==='人'?'成员':(m.model||'未知')+' · '+(m.adapter||'未知'))}</small></div>`).join('')}</div>
 <div id="axis" tabindex="0" role="group" aria-label="消息时间轴" aria-describedby="axisHelp"><div id="paper"></div></div></div>
 <small id="axisHelp">← → 逐条定位，Home / End 跳至首末条。也可在实时流按回车查看线程。</small>
 <div class="legend"><span>● 已确认</span><span>○ 待确认</span><span class="amber">◆ 未解决</span><small>箭头指向接收人</small></div>
 <div id="threadPanel"></div></section>
 <aside class="live"><div class="row"><h2>实时流</h2><small>最新在上</small></div>
 <div id="feed">${[...items].reverse().map(m=>`<button class="event ${unresolved(m)?'issue':''}" data-op="focus" data-id="${m.id}">
 <small>${stamp(m.at,!filters.window)} · ${e(m.sender)} → ${e(m.to)} · #${m.id}</small>
 <span>${e(m.body.slice(0,160))}${m.body.length>160?'…':''}</span>
 <small class="${unresolved(m)?'amber':''}">${unresolved(m)?'◆ 未解决':!validStage(m)?'○ 未知':m.stage===3?'● 已确认':'○ 待确认'} · 线程 ${m.thread}</small></button>`).join('')||'<small>没有符合条件的消息</small>'}</div></aside></div>`
}
const rowHeight=68
const pointY=key=>chart.lanes.get(key)*rowHeight+rowHeight/2
function arrow(p){
 const {m,x,y,to}=p,up=y>to,loop=y===to
 const label=`#${m.id} ${date(m.at)} ${m.sender} → ${m.to} · 线程 ${m.thread} · ${unresolved(m)?'未解决':stageText(m)}`
 return `<button data-op="focus" data-id="${m.id}" title="${e(label)}" aria-label="${e(label)}"
 class="arrow ${up?'up':''} ${loop?'loop':''} ${unresolved(m)?'issue':m.stage===3?'solid':''}"
 style="left:${x}px;top:${Math.min(y,to)-(loop?13:0)}px;height:${Math.abs(y-to)||26}px">
 <i class="shaft"></i><i class="head"></i><i class="dot"></i><i class="ring"></i>
 ${unresolved(m)?`<span class="caption ${x>chart.width-108?'left':''}">#${m.thread} 未解决</span>`:''}</button>`
}
function drawAxis(){
 const axis=$('#axis'),paper=$('#paper'),{items,end,lanes,canvas}=chart
 const start=filters.window?end-2700:items.reduce((v,m)=>Math.min(v,m.at),end)
 const span=Math.max(1,end-start),width=Math.max(axis.clientWidth,320),height=lanes.size*rowHeight
 // 密集段按发送序号展开，刻度改为消息实时时间，避免伪造均匀的时间间距。
 const points=items.map(m=>({m,x:Math.round(32+(width-64)*(m.at-start)/span),y:pointY(m.sender),to:pointY(m.to)}))
 const dense=points.some((p,i)=>i&&p.x-points[i-1].x<26)
 if(dense)points.forEach((p,i)=>p.x=32+i*Math.max(32,(width-64)/Math.max(1,points.length-1)))
 Object.assign(chart,{points,width:Math.max(width,(points.at(-1)?.x||0)+32),height,dense})
 $('#hint').textContent=dense?'按发送顺序展开 · 点箭头查看原时间和线程':'点箭头查看线程'
 const ticks=[]
 if(dense){
  let last=-100
  for(const p of points)if(p.x-last>=80){ticks.push([p.x,p.m.at]);last=p.x}
 }else{
  const step=filters.window?600:Math.max(1,Math.ceil(span/Math.max(2,Math.floor(width/100))))
  for(let at=Math.ceil(start/step)*step;at<=end;at+=step)ticks.push([32+(width-64)*(at-start)/span,at])
 }
 paper.style.width=chart.width+'px'
 paper.style.height=height+32+'px'
 paper.className=dense?'dense':''
 paper.innerHTML=[...lanes.values()].map(i=>`<i class="lane" style="top:${i*rowHeight+rowHeight/2}px"></i>`).join('')+
 ticks.map(([x,at])=>`<time style="left:${x}px" title="${date(at)}">${stamp(at,false)}</time>`).join('')+
 (canvas?'<canvas aria-hidden="true"></canvas>':points.map(arrow).join(''))
 if(canvas){
  axis.onscroll=paint
  const c=$('canvas')
  c.onclick=ev=>{
   const x=ev.offsetX+axis.scrollLeft,y=ev.offsetY
   const hit=points.find(p=>Math.abs(x-p.x)<=12&&y>=Math.min(p.y,p.to)-14&&y<=Math.max(p.y,p.to)+14)
   if(hit)locate(hit.m.id,true,true)
  }
  paint()
 }
}
function paint(){
 const c=$('#paper canvas')
 if(!c)return
 const axis=$('#axis'),w=axis.clientWidth,h=chart.height,left=axis.scrollLeft,r=devicePixelRatio
 if(c.width!==Math.round(w*r)||c.height!==Math.round(h*r)){
  c.width=Math.round(w*r);c.height=Math.round(h*r)
  c.style.width=w+'px';c.style.height=h+'px'
 }
 const ctx=c.getContext('2d')
 ctx.setTransform(r,0,0,r,0,0)
 ctx.clearRect(0,0,w,h)
 for(const p of chart.points){
  const {m,y,to}=p,x=p.x-left
  if(x<-24||x>w+24)continue
  const dir=Math.sign(to-y)||1,loop=y===to,top=loop?y-12:y,bottom=loop?y+12:to
  if(m.id===focused){ctx.fillStyle='#e3eee9';ctx.fillRect(x-12,0,24,h)}
  ctx.fillStyle=ctx.strokeStyle=unresolved(m)?'#a35b0a':'#18594b'
  ctx.lineWidth=m.id===focused?2.5:1.5
  ctx.beginPath();ctx.moveTo(x,top)
  if(loop){ctx.lineTo(x+9,top);ctx.lineTo(x+9,bottom)}
  ctx.lineTo(x,bottom)
  ctx.lineTo(x-4,bottom-6*dir);ctx.moveTo(x,bottom);ctx.lineTo(x+4,bottom-6*dir);ctx.stroke()
  ctx.beginPath()
  if(unresolved(m)){
   ctx.moveTo(x-6,top);ctx.lineTo(x,top-6);ctx.lineTo(x+6,top);ctx.lineTo(x,top+6);ctx.closePath()
  }else ctx.arc(x,top,5,0,2*Math.PI)
  if(m.stage!==3)ctx.fillStyle='#fff'
  ctx.fill();ctx.stroke()
  if(unresolved(m)&&m.id===focused){
   const text='#'+m.thread+' 未解决'
   ctx.font='12px "Microsoft YaHei UI",sans-serif'
   const width=ctx.measureText(text).width
   const labelX=x+width+12<w?x+9:x-9-width
   ctx.fillStyle='white'
   ctx.fillRect(labelX,top-21,width,16)
   ctx.fillStyle='#945200'
   ctx.fillText(text,labelX,top-9)
  }
 }
}
function locate(id,alignFeed=false,announce=false){
 const p=chart.points.find(x=>x.m.id===id),panel=$('#threadPanel')
 if(!p){
  panel.innerHTML=empty('当前范围内没有消息','可切换至全部时间，或清除筛选。',btn('显示全部消息','reset'))
  return
 }
 focused=id
 const axis=$('#axis')
 if(p.x<axis.scrollLeft+18||p.x>axis.scrollLeft+axis.clientWidth-18)axis.scrollLeft=p.x-axis.clientWidth/2
 document.querySelectorAll('[data-op="focus"][aria-current]').forEach(x=>x.removeAttribute('aria-current'))
 document.querySelectorAll(`[data-op="focus"][data-id="${id}"]`).forEach(x=>x.setAttribute('aria-current','true'))
 if(chart.canvas)paint()
 const ms=s.messages.filter(m=>m.thread===p.m.thread)
 if(panel.dataset.thread!==String(p.m.thread)){
  panel.dataset.thread=p.m.thread
  panel.innerHTML=conversation(ms,id)
 }
 panel.querySelector('.marked')?.classList.remove('marked')
 const target=panel.querySelector(`[data-msg="${id}"]`)
 target.classList.add('marked')
 reveal(panel,target)
 if(alignFeed)reveal($('#feed'),$(`.event[data-id="${id}"]`))
 if(announce){
  const m=p.m
  $('#announcement').textContent=`消息 #${id}，${date(m.at)}，${m.sender} 发给 ${m.to}，线程 ${m.thread}，${stageText(m)}${unresolved(m)?'，未解决':''}`
 }
}
function reveal(box,el){
 const top=el.getBoundingClientRect().top-box.getBoundingClientRect().top
 if(top<0||top+el.offsetHeight>box.clientHeight){
  box.scrollTop+=top-8
  if(box.id==='feed')box.dataset.auto=String(box.scrollTop)
 }
}
function initBoard(){
 drawAxis()
 locate(focused,true)
 $('#axis').onkeydown=ev=>{
  const currentId=Number(ev.target.closest('.arrow')?.dataset.id)||focused
  const index=chart.items.findIndex(m=>m.id===currentId)
  const keys={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:chart.items.length-1}
  if(!Object.hasOwn(keys,ev.key)||index<0)return
  ev.preventDefault()
  const m=chart.items[keys[ev.key]]
  if(!m)return
  locate(m.id,true,true)
  if(ev.target.closest('.arrow'))$('.arrow[aria-current]')?.focus({preventScroll:true})
 }
 const feed=$('#feed')
 let frame
 feed.onscroll=()=>{
  if(feed.dataset.auto===String(feed.scrollTop)){delete feed.dataset.auto;return}
  cancelAnimationFrame(frame)
  frame=requestAnimationFrame(()=>{
   if(!feed.isConnected)return
   const rect=feed.getBoundingClientRect()
   const end=feed.scrollTop+feed.clientHeight>=feed.scrollHeight-1
   let low=0,high=feed.children.length-1
   while(low<high){
    const mid=(low+high)>>1
    if(feed.children[mid].getBoundingClientRect().bottom>rect.top+8)high=mid
    else low=mid+1
   }
   const item=end?feed.lastElementChild:feed.children[low]
   if(item?.dataset.id)locate(+item.dataset.id)
  })
 }
}

let recordTab='决定',recordTask='',cutoff='',term=''
const recordTabs=['决定','圆桌','有效记忆','只读回放']
function records(){
 const t=s.tasks[recordTask]||current()||tasks()[0]
 recordTask=t?.id
 const header=`<section class="page records"><h1>决定与知识</h1>
 <div class="row tabs">${recordTabs.map(x=>btn(x,'recordTab',x,x===recordTab?'primary':'')).join('')}</div>
 ${recordTab==='有效记忆'?`<div class="row library"><b>${e(s.library?.name||'项目知识库')}</b>
 ${can('knowledge')?btn('配置知识库','configureLibrary','','link'):''}
 <div class="actions push">${(s.library?.topics||[]).map(x=>btn(x,'topic',x,term===x?'primary':'')).join('')}</div></div>`:''}`
 if(recordTab==='决定')return header+proposals()+'</section>'
 if(!t)return header+empty('暂无任务','请先建立任务。')+'</section>'
 const choose=dropdown('recordTask','选择任务',tasks().map(k=>[k.id,k.id+' · '+k.title]),t.id)
 const trace=recordTab==='只读回放'
 const content=trace?`<div class="row"><label>截至事件 <input id="through" type="number" min="0" placeholder="最新" value="${e(cutoff)}"></label>
 ${btn('回放此任务','play',t.id)}${btn('全项目统计','play')}</div><section id="report" aria-live="polite"><p>按事件序号查阅，不会重发请求。</p></section>`:
 recordTab==='圆桌'?meetings(t):memories(t)
 return header+`<div class="row switcher">${choose}<small>裁决 · ${e(t.decider)}　复核 · ${e(t.reviewer)}</small></div>${content}</section>`
}
function meetings(t){
 const items=t.meetings||[],m=items.at(-1)
 const active=!paused(t)&&!ended(t)&&!['待审查','待验收'].includes(t.state)
 const start=active&&(owner()||t.decider===s.me)&&(!m||m.stop&&(!m.round||m.minutes||m.superseded))
 const summary=`<div class="row"><small>独立提交 → 公开质询 → 纪要 → 提案裁决</small>${start?btn('召集圆桌','convene',t.id,'primary'):''}</div>`
 return summary+([...items].reverse().map(a=>{
  const ready=a===m&&active&&!a.stop&&a.participants.includes(s.me)&&!a.entries.some(v=>v.by===s.me&&v.round===a.round)
  const notes=a.minutes
  const write=a===m&&active&&a.stop&&!a.superseded&&a.round&&!notes&&s.me===t.decider
  return `<article class="paper"><div class="row"><h2>#${a.id} · ${e(a.topic)}</h2>${badge(a.stop||a.phase)}</div>
  <small>${e(a.participants.join('、'))} · 质询 ${a.round}/${a.rounds} 轮 · 发言预算 ${a.budget} 次 · 截止 ${date(a.deadline)}</small>
  ${!a.round?'<p>盲交期间只显示自己的稿件。未收齐即停止的稿件不公开。</p>':''}
  ${a.entries.map(v=>`<div class="entry"><b>${e(v.by)} · ${v.round?'第 '+v.round+' 轮质询':'独立意见'}</b><p>${e(v.body)}</p><small>依据 · ${e(v.basis)}</small></div>`).join('')}
  ${notes?`<h3>纪要 · ${e(notes.signer.id)}</h3><p>共识 · ${e(notes.consensus)}</p><p>分歧 · ${e(notes.dispute)}</p><p>依据 · ${e(notes.basis)}</p>
  ${notes.pending.map(i=>`<p>待决 · ${e(i.body)} → ${e(i.owner)}</p>`).join('')}
  <small>候选 ${notes.candidates.map(id=>'#'+id).join('、')} · 请在「决定」中单独裁决</small>`:''}
  <div class="actions">${ready?btn(a.round?'提交质询':'独立提交',a.round?'challenge':'opinion',t.id,'primary'):''}
  ${write?btn('整理纪要','minutes',t.id,'primary'):''}</div></article>`
 }).join('')||empty('暂无圆桌','需要至少两个获授权的参会身份。'))
}
function memoryRows(rows,history=false){
 return rows.map(k=>{
  const t=s.tasks[k.task],edit=!history&&s.me===(k.kind==='决定'?t.decider:t.reviewer)
  return `<article class="paper"><div class="row"><b>#${k.id} · ${e(k.kind)} v${k.version} · 摘要 ${k.revision||1}</b>${badge(k.status)}</div>
  <p>${e(k.body)}</p><small>适用 ${e(k.scope)} · 来源 ${e(k.source)} · 签署 ${e(k.signer||'未知')}${k.expires?' · 到期 '+date(k.expires):''}</small>
  ${history?(k.changes||[]).map(x=>`<p>${e(x.signer.id)} · ${e(x.reason)}</p>`).join(''):''}
  ${k.tags?.length?`<p class="tagline">${k.tags.map(tag=>`<span>${e(tag)}</span>`).join('')}<small>整理 · ${e(k.indexed_by)}</small></p>`:''}
  <div class="actions">${edit?btn('纠错摘录','correct',k.id)+btn('设置过期','expire_memory',k.id)+btn('撤回','withdraw',k.id):''}
  ${!history&&can('knowledge')?btn('整理标签','tagMemory',k.id):''}</div></article>`
 }).join('')||empty('没有匹配的知识','通过裁决或验收后自动生成。')
}
const matchesMemory=k=>[k.body,...(k.tags||[])].some(x=>x.toLowerCase().includes(term.toLowerCase()))
function memories(t){
 const allowed=owner()||[t.decider,t.reviewer].includes(s.me)
 return `<div class="row"><input id="term" type="search" value="${e(term)}" placeholder="检索有效摘要" aria-label="检索有效摘要">
 ${allowed?btn('追溯历史','past',t.id):''}</div><section id="matches">${memoryRows(related(s.knowledge,t).filter(matchesMemory))}</section>`
}
function timeline(data){
 const number=x=>x==null?'未知':Number(x.toFixed(3))
 const percent=x=>x==null?'未知':number(x*100)+'%'
 return data.groups.map(g=>`<article class="paper"><b>${e(g.type||'未知')} · ${e(g.difficulty||'未知')} · ${e(g.models.join('、'))}</b>
 <small>${e(g.resources||'未知')}${g.slots!=null?' · 槽位 '+g.slots+' / 共享 '+g.shared:''}</small>
 <h2>结案通过率 ${percent(g.rate)}（${g.passed} / ${g.total}）</h2>
 <p>已取消 ${g.cancelled} · 已阻塞 ${g.blocked} · 其他未结 ${g.pending}</p>
 <h2>尝试通过率 ${percent(g.attempts.rate)}（${g.attempts.passed} / ${g.attempts.total}）</h2>
 <p>失败 ${g.attempts.failed} 次 · 退回 ${g.attempts.returned} 次 · 执行失败 ${g.attempts.execution_failed} 次 · 历史不全 ${g.attempts.unknown_tasks} 项</p>
 <small>同一代次的失败只计一次。以下合计仅含已结案任务。</small>
 <p>合计历时 ${number(g.seconds)} 秒 · 合计等待 ${number(g.wait)} 秒 · 人员身份操作 ${number(g.manual)} 次</p>
 ${owner()?'<p>合计 '+money(g.actual)+' · 缺费用 '+g.missing+' 笔任务 · 单次成功 '+(g.unit==null?'未知':money(Math.round(g.unit)))+'</p>':''}</article>`).join('')+
 (data.events.map(v=>`<div class="entry"><small>#${v.seq} · ${date(v.at)} · ${e(v.task)} · ${e(v.actor)}</small>
 <p><b>${e(ops[v.action]||v.action)}</b>　${e(v.state||'未知')} ${e(v.decision||'')} ${e(v.reason||'')}</p>
 ${(v.published||[]).map(x=>`<p>${e(x.by)} · ${e(x.body)} · ${e(x.basis)}</p>`).join('')}
 ${v.challenge?'<p>'+e(v.challenge.body)+'</p>':''}
 ${v.minutes?'<p>分歧 · '+e(v.minutes.dispute)+'　依据 · '+e(v.minutes.basis)+'</p>':''}
 ${v.basis?'<p>'+e(v.basis)+'</p>':''}
 ${Object.entries(v.ledger||{}).map(([id,c])=>`<small>${e(id)} · ${e(c.status)} · ${money(c.actual)}</small>`).join('')}</div>`).join('')||empty('该区间没有可见事件'))
}
async function recordAction(op,id){
 const t=s.tasks[recordTask],m=t?.meetings?.at(-1),task=t?.id
 if(op==='recordTab'){recordTab=id;return render()}
 if(op==='play'){
  const target=$('#report')
  cutoff=$('#through').value
  target.textContent='读取事件…'
  const data=await api('replay?task='+encodeURIComponent(id)+(cutoff?'&through='+encodeURIComponent(cutoff):''))
  if(target.isConnected)target.innerHTML=timeline(data)
  return
 }
 if(op==='past'){
  const rows=await api('knowledge?history=1&task='+encodeURIComponent(task))
  if(recordTask===task&&recordTab==='有效记忆')dialog('历史记录 · '+task,memoryRows(rows,true),async()=>{})
  return
 }
 if(op==='convene')return dialog('召集圆桌',inputs('议题','topic')+
   inputs('参会身份（逗号分隔）','people','',t.members.filter(k=>!t.independent||k!==t.reviewer).join(','))+
   inputs('质询轮数','rounds','','1','number')+inputs('总发言预算（含独立稿）','budget','','10','number')+
   inputs('时限（秒）','seconds','','900','number'),x=>send(op,{task,topic:x.topic,
    participants:x.people.split(/[,，]/).map(k=>k.trim()),rounds:+x.rounds,budget:+x.budget,seconds:+x.seconds}))
 if(op==='minutes')return dialog('整理纪要',area('共识','consensus')+area('分歧','dispute')+area('依据','basis')+
  '<label>待决项（每行一项，格式为 处理人|内容）<textarea name="items"></textarea></label>',
  x=>send(op,{...x,task,meeting:m.id,pending:x.items.split(/\n/).filter(v=>v.trim()).map(line=>{
   const [who,...body]=line.split('|')
   return {owner:who.trim(),body:body.join('|').trim()}
  })}))
 if(['opinion','challenge'].includes(op))return dialog(ops[op],area(m.round?'公开质询':'候选提案正文')+area('依据','basis'),
  x=>send(op,{...x,task,meeting:m.id,round:m.round}))
 const extra=op==='correct'?area('签署原文中的连续摘录（至多 500 字）'):op==='expire_memory'?inputs('到期时间','until','','','datetime-local'):''
 return dialog(ops[op],extra+area('理由','reason'),x=>send(op,{...x,task,id:+id,expires:x.until?Math.floor(Date.parse(x.until)/1000):undefined}))
}
const recordOps={convene:'召集圆桌',opinion:'独立提交',challenge:'公开质询',minutes:'整理纪要',withdraw:'撤回摘要',correct:'纠错摘录',expire_memory:'设置过期'}
Object.assign(ops,recordOps)

function render(keep=false){
 const cursor=keep&&document.activeElement?.id==='memberSearch'?
   [document.activeElement.selectionStart,document.activeElement.selectionEnd]:null
 const q=queues(),app=$('#app'),y=window.scrollY,positions=new Map()
 const active=document.activeElement
 const regions='.list,.detail,.evidence,#feed,#axis,.live'
 if(keep)for(const el of app.querySelectorAll(regions))positions.set(el.id||el.className,[el.scrollLeft,el.scrollTop])
 const opened=keep?[...app.querySelectorAll('details[open]')].map(el=>el.querySelector('summary').textContent):[]
 const pages=[()=>workspace(q),board,inbox,records,costs,presence,roadmap]
 app.innerHTML=`<header><div class="logo">${icon(0)}Agent工作台</div>
 ${owner()?`<button class="project" data-op="folder" title="在资源管理器中打开 ${e(s.title)}">▱　${e(s.title)}</button>`:`<span class="project" title="${e(s.title)}">${e(s.title)}</span>`}
 <nav class="${menu?'expanded':''}">${nav.map((x,i)=>`<button data-op="view" data-id="${i}" ${view===i?'aria-current="page"':''}>${x}${i===2?` <b>${q.get('待确认').length}</b>`:''}</button>`).join('')}</nav>
 <div class="status push"><button class="presence-link" data-op="view" data-id="5" title="当前在线 · ${e(s.online.join('、'))}" aria-label="当前在线　${s.online.length} 个身份"><i></i>${s.online.length} 在线</button>
 <button class="link" id="sync" data-op="refresh" title="刷新本机数据"></button></div>
 <button data-op="menu" class="mobile" aria-expanded="${menu}">${nav[view]||pagesTitle[view]} ▾</button></header>
 <main>${pages[view]()}</main>`
 syncStatus()
 if(view===5){
  filterMembers()
  if(cursor){$('#memberSearch').focus({preventScroll:true});$('#memberSearch').setSelectionRange(...cursor)}
 }
 placeEvidence()
 for(const el of app.querySelectorAll('details'))if(opened.includes(el.querySelector('summary').textContent))el.open=true
 if(view===1)initBoard()
 for(const el of app.querySelectorAll(regions)){
  const pos=positions.get(el.id||el.className)
  if(pos){el.scrollTo(...pos);if(el.id==='feed')el.dataset.auto=String(el.scrollTop)}
 }
 window.scrollTo(0,keep?y:0)
 // 保留键盘操作位置。跨过 Canvas 阈值时转到同一消息的实时流按钮。
 if(!active.isConnected){
  const {op,id}=active.dataset
  let next=active.id?document.getElementById(active.id):null
  if(op==='focus'){
   const cls=active.classList.contains('arrow')&&!chart.canvas?'arrow':'event'
   next=$(`.${cls}[data-id="${id}"]`)||$('#axis')
  }else if(op){
   next=[...app.querySelectorAll('[data-op]')].find(el=>el.dataset.op===op&&el.dataset.id===id&&el.getClientRects().length)
  }
  next?.focus({preventScroll:true})
 }
}
function placeEvidence(){
 const panel=$('.evidence')
 const parent=matchMedia('(width < 1280px)').matches?$('#compact'):$('.layout')
 if(panel&&parent!==panel.parentNode)parent.append(panel)
}
window.addEventListener('resize',()=>{
 placeEvidence()
 if($('#axis')){drawAxis();locate(focused)}
})
function syncStatus(){
 const sync=$('#sync')
 if(!sync)return
 sync.classList.toggle('red',!online)
 sync.textContent=online?'● 已同步 · r'+s.revision:'○ 连接中断 · 重试'
}
function animate(old){
 if(!old||old.revision===s.revision)return
 const previous=new Map(old.messages.map(m=>[m.id,validStage(m)?m.stage:NaN]))
 const added=s.messages.filter(m=>!previous.has(m.id))
 const advances=s.messages.filter(m=>validStage(m)&&m.stage>previous.get(m.id))
 if(added.length||advances.length)$('#announcement').textContent=`新增 ${added.length} 条消息，${advances.length} 条回执更新，未确认 ${s.messages.filter(unread).length} 条`
 if(matchMedia('(prefers-reduced-motion: reduce)').matches)return
 function pulse(m,cls){
  if(view===1&&chart.canvas){
   const p=chart.points.find(x=>x.m.id===m.id),axis=$('#axis')
   if(p&&p.x>=axis.scrollLeft&&p.x<=axis.scrollLeft+axis.clientWidth){
    $('#paper').insertAdjacentHTML('beforeend',arrow(p))
    const overlay=$('#paper').lastElementChild
    overlay.classList.add('overlay')
    setTimeout(()=>overlay.remove(),600)
   }
  }
  $(`.arrow[data-id="${m.id}"]`)?.classList.add(cls)
  $(`[data-msg="${m.id}"]`)?.classList.add(cls)
 }
 for(const m of added.length>3?added.slice(-1):added)pulse(m,'arrival')
 for(const m of advances){
  pulse(m,'advance')
  const bars=document.querySelectorAll(`[data-msg="${m.id}"] .receipt i`)
  for(let i=previous.get(m.id)+1;i<=m.stage;i++){
   if(bars[i])bars[i].style.animationDelay=(i-previous.get(m.id)-1)*120+'ms'
   bars[i]?.classList.add('light')
  }
 }
}
function applySnapshot(data,force=false){
 if(s&&data.revision<s.revision)return
 const old=s
 online=true
 if(!force&&view!==5&&old?.revision===data.revision&&old.online.join()===data.online.join()&&
  old.events.at(-1)?.seq===data.events.at(-1)?.seq&&Object.keys(old.members).length===Object.keys(data.members).length&&
  old.knowledge.length===data.knowledge.length&&
  !tasks().some(t=>t.meetings?.at(-1)?.phase!==data.tasks[t.id]?.meetings?.at(-1)?.phase)&&
  old.files.every((f,i)=>f.integrity===data.files[i]?.integrity)&&
  !tasks().some(t=>t.holder===s.me&&t.lease<=Date.now()/1000&&t.id===selected&&$('.detail [data-op="block"]'))&&
  !(view===1&&filters.window&&chart.items.some(m=>m.at<Date.now()/1000-2700))){
  syncStatus()
  return
 }
 s=data
 render(!!old)
 animate(old)
}
document.addEventListener('input',ev=>{
 if(ev.target.id==='memberSearch'){memberQuery=ev.target.value;filterMembers()}
 if(ev.target.id==='term'){
  term=ev.target.value
  $('#matches').innerHTML=memoryRows(s.knowledge.filter(k=>k.task===recordTask&&matchesMemory(k)))
 }
})
document.addEventListener('change',ev=>{
 const {id,value}=ev.target
 if(id==='filter'){filter=value;selected=null}
 else if(id==='recordTask'){recordTask=value;term='';cutoff=''}
 else if(id==='order')order=value
 else if(Object.hasOwn(filters,id))filters[id]=value
 else return
 render()
})
document.addEventListener('keydown',ev=>{
 if(ev.key==='Escape'&&!$('#modal').open&&(drawer||menu)){drawer=menu=false;render()}
})
document.addEventListener('click',async ev=>{
 const button=ev.target.closest('[data-op]')
 if(!button)return
 const {op,id}=button.dataset,t=current(),base={task:t?.id,epoch:t?.epoch,frozen:t?.frozen}
 try{
  if(op==='close')return $('#modal').close()
  if(op==='folder')return await api('folder',{})
  if(Object.hasOwn(extraActions,op))return await extraActions[op](id)
  if(['play','past','recordTab'].includes(op)||Object.hasOwn(recordOps,op))return await recordAction(op,id)

  if(op==='menu'){menu=!menu;drawer=false;return render(true)}
  if(op==='drawer'){drawer=!drawer;menu=false;return render(true)}
  menu=drawer=false
  if(op==='view'){view=+id;return render()}
  if(op==='pick'){if(!button.closest('.list'))filter='';selected=id;view=0;return render()}
  if(op==='filter'){filter=filter===id?'':id;selected=null;return render()}
  if(op==='open'){filters.open=!filters.open;return render()}
  if(op==='reset'){Object.assign(filters,{actor:'',task:'',thread:'',open:false,window:''});return render()}
  if(op==='focus')return locate(+id,true,true)
  if(op==='inbox'){inboxId=+id;return render()}
  if(op==='create')return create()
  if(op==='post')return compose(t)
  if(op==='refresh')return await refresh(true)
  if(op==='limit')return dialog('设置费用上限',inputs('人民币（元，最多六位小数）','amount'),x=>{
    if(!/^\d+(\.\d{1,6})?$/.test(x.amount))throw Error('请输入有效金额')
    return send(op,{task:id||null,value:Math.round(Number(x.amount)*1e6)})
  })
  if(op==='pause') await send(op,{task:id||null,value:!(s.tasks[id]||s).paused})
  else if(['receipt','resolve','reply'].includes(op)){
   const m=s.messages.find(m=>m.id===+id)
   if(op==='reply') return compose(s.tasks[m.task],m)
   await send(op,{task:m.task,id:m.id,stage:m.stage+1})
  }else if(['approve','reject'].includes(op))await send(op,{task:s.proposals.find(p=>p.id===+id).task,proposal:+id})
  else if(op==='claim')await send(op,base)
  else if(op==='enqueue')return dialog(ops[op],'<p>事件将由已配置的 L2 宿主处理，可能产生费用。请先确认本次样本授权与限额。</p>',
   ()=>send(op,{task:t.id,ticket:crypto.randomUUID()}))
  else {
   let form=['submit','progress','propose'].includes(op)?area('内容'):area('依据或原因','reason')
   if(op==='file')form=inputs('项目内相对路径','path','Workflow/成果.txt')+inputs('文件来源','source')
   if(op==='override')form=select('选择合规方式','mode',t.plan.candidates.filter(x=>x.reasons.every(r=>['历时较长','同耗时优先低成本和少人'].includes(r))).map(x=>[x.mode,x.mode]))+form
   return dialog(ops[op]||'改选方式',form,x=>send(op,{...base,...x}))
  }
  await refresh()
 }catch(ex){notice(ex.message)}
})
async function connect(){
 try{
  await send('heartbeat')
  await refresh()
  const pulse=setInterval(()=>send('heartbeat').catch(()=>notice('等待本地服务恢复')),20000)
  while(true){
   try{
    const data=await api('board?wait='+s.revision)

    applySnapshot(data)
   }catch(ex){
    if(ex.expired){
     clearInterval(pulse)
     sessionStorage.removeItem('agentboard')
     $('#modal').close();$('#issued').close();$('#form').replaceChildren()
     $('#app').textContent='入口已失效，请向负责人申请新入口。'
     return
    }
    online=false;syncStatus();await new Promise(r=>setTimeout(r,3000))
   }
  }
 }catch(ex){$('#app').textContent=ex.message}
}

const pagesTitle={5:'当前在线',6:'阶段总览'}
const splitNames=value=>value.split(/[,，\n]/).map(x=>x.trim()).filter(Boolean)
let memberQuery=''
function filterMembers(){
 const query=memberQuery.trim().toLowerCase()
 let found=0
 for(const card of document.querySelectorAll('.people .person')){
  const m=s.members[card.dataset.member]
  card.hidden=![card.dataset.member,m.kind,m.adapter,m.model,m.binding?.spec.name,card.dataset.member==='owner'?'项目负责人':'']
    .some(v=>String(v||'').toLowerCase().includes(query))
  if(!card.hidden)found++
 }
 $('#memberCount').textContent=query?(found?'找到 '+found+' 名成员':'未找到匹配成员'):''
}
function presence(){
 const ids=Object.keys(s.members).filter(id=>!s.members[id].deleted).sort((a,b)=>Number(s.online.includes(b))-Number(s.online.includes(a)))
 const active=ids.filter(id=>s.members[id].active)
 const agents=ids.filter(id=>s.members[id].kind==='Agent')
 const busy=tasks().filter(t=>t.holder&&t.state==='执行中'&&t.lease>Date.now()/1000)
 return `<section class="overview">
 <div class="row page-head"><div><small>项目 / ${e(s.title)}</small><h1>当前在线</h1></div>
 <div class="actions push">${btn('返回工作台','view',0,'link')}${owner()?btn('＋ 登记受信宿主','registerHost','','primary'):''}</div></div>
 <div class="summary-band"><div><small>在线身份</small><strong>${s.online.length} <small>/ ${ids.length}</small></strong></div>
 <div><small>在线 Agent</small><strong>${agents.filter(i=>s.online.includes(i)).length} <small>/ ${agents.length}</small></strong></div>
 <div><small>可见执行任务</small><strong>${busy.length}</strong></div>
 <div><small>已停用或到期</small><strong>${ids.length-active.length}</strong></div></div>
 ${owner()?runtimePanel():''}
 <div class="row member-head"><h2>项目成员</h2>
 <label class="member-search"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
 <input type="search" id="memberSearch" aria-label="搜索项目成员" placeholder="搜索身份、模型或接入方式" value="${e(memberQuery)}"></label>
 <small id="memberCount" role="status"></small><small class="push">最近 35 秒内有心跳即在线 · 在线不代表模型在运行</small></div>
 ${s.instruction?`<blockquote><b>维护委托</b><p>${e(s.instruction)}</p><small>${rightsText(s.maintenance)}</small></blockquote>`:''}
 <div class="people">${ids.map(id=>{
  const m=s.members[id],here=s.online.includes(id),h=m.host
  const work=busy.filter(t=>t.holder===id)
  const state=!m.authorized?'已撤销':!m.active?'到期或不可用':here?'在线':m.binding?'宿主驱动':h&&!h.issued?'待签发':'离线'
  return `<article class="person" data-member="${e(id)}"><div class="row"><div class="avatar">${e(id.slice(0,1).toUpperCase())}</div>
  <div><b>${e(id)}${s.me===id?' · 我':''}</b><br><small>${id==='owner'?'项目负责人':e(m.kind)}</small></div>
  <span class="push badge ${here?'green':!m.active?'red':'neutral'}">${here?'●':'○'} ${state}</span></div>
  <p>${m.kind==='Agent'?e(m.model)+'　·　'+e(m.adapter):'本机工作台'}</p>
  <small>${m.seen?'最后心跳 '+stamp(m.seen):here?'心跳有效':'未收到有效心跳'}${m.until?'　·　授权至 '+stamp(m.until):''}</small>
  <div class="worklinks">${work.map(t=>btn((t.code||t.id)+' '+t.title,'pick',t.id,'link')).join('')||'<small>暂无可见执行任务</small>'}</div>
  ${m.binding?bindingCard(id,m):h?`<small>${rightsText(h.rights)}</small><div class="actions">
   ${!h.rights.length&&s.routes.some(r=>r.kind===m.adapter&&r.models.includes(m.model))?btn('交接运行','bindAgent',id):''}
   ${m.active?btn(h.issued?'重新签发':'签发入口','issueHost',id,'primary'):''}
   ${btn('编辑授权','registerHost',id)}${m.authorized?btn('撤销','revokeHost',id,'link red'):''}
   ${btn('删除','deleteMember',id,'link red')}</div>`:''}</article>`
 }).join('')}</div>
 ${owner()?'<p class="muted">入口只在当前本机服务有效。登记身份不会自动启动模型或产生调用费用。</p>':''}</section>`
}
function rightsText(rights){
 return rights.map(x=>x==='create'?'创建阶段与任务':'配置知识库与标签').join(' · ')||'普通任务成员'
}
function registerHost(id){
 const m=s.members[id],h=m?.host,attr=id?'readonly':''
 dialog(id?'编辑授权 · '+id:'登记受信宿主',`<p class="muted">为一个独立 Agent 绑定身份。请勿填写密钥或口令。</p>
 <label>身份编号<input required name="actor" ${attr} value="${e(id)}" placeholder="例如 codex-dev" pattern="[A-Za-z][A-Za-z0-9_\\-]{0,63}"></label>
 <label>模型标识<input required name="model" ${attr} value="${e(m?.model)}" placeholder="按实际登记，未核实请填未知"></label>
 <label>接入方式<input required name="adapter" ${attr} value="${e(m?.adapter)}" placeholder="例如 Codex 本机客户端"></label>
 ${inputs('授权依据与范围','grant','仅填写批准处理的内容',m?.grant||'')}
 <label>自保存起有效（小时）<input type="number" min="1" max="8760" required name="hours" value="8"></label>
 <details class="admin"><summary>高级 · Agent 维护</summary>
 <label class="check"><input type="checkbox" name="allowCreate" ${h?.rights.includes('create')?'checked':''}>允许创建阶段卡与任务卡</label>
 <label class="check"><input type="checkbox" name="allowKnowledge" ${h?.rights.includes('knowledge')?'checked':''}>允许配置项目知识库与可见条目的标签</label>
 <label>维护指令（授权时必填）<textarea name="brief" maxlength="1000" placeholder="例如 将迭代拆成任务并按模块整理知识">${e(h?.brief)}</textarea></label>
 <small>不授予审批、签发、费用或系统操作权限。</small></details>
 ${id?'<p class="amber">保存后旧入口立即失效，需要重新签发。</p>':''}`,
 x=>send('host_save',{actor:x.actor,model:x.model,adapter:x.adapter,grant:x.grant,seconds:+x.hours*3600,epoch:h?.epoch,
     rights:[...(x.allowCreate?['create']:[]),...(x.allowKnowledge?['knowledge']:[])],brief:x.brief}))
}
function issueHost(id){
 const host=s.members[id].host
 dialog('签发入口 · '+id,inputs('接入会话编号','session','按实际会话填写',crypto.randomUUID())+
 '<small>默认生成本次本机接入会话号。已有真实会话号时请替换。重签后原入口立即失效。</small>',async x=>{
  const result=await api('entry',{actor:id,epoch:host.epoch,session:x.session})
  $('[data-op=copyEntry]').textContent='复制入口'
  $('#issued input').value=result.entry
  $('#issued').showModal()
 })
}
$('#issued').addEventListener('close',()=>{$('#issued input').value=''})
function roadmap(){
 const list=tasks(),stages=list.filter(t=>t.phase)
 const other=list.filter(t=>!t.phase&&!t.parent)
 return `<section class="overview">
 <div class="row page-head"><div><small>项目 / ${e(s.title)}</small><h1>阶段总览</h1></div>
 <div class="actions push">${btn('返回工作台','view',0,'link')}${can('create')?btn('＋ 新建阶段卡','phase','','primary'):''}</div></div>
 <p class="muted">按阶段拆分工作。进度按可见的直属任务验收数计算，阶段卡须单独验收。</p>
 ${stages.map(t=>{
  const kids=list.filter(k=>k.parent===t.id),done=kids.filter(ended=>ended.state==='已完成').length
  return `<article class="milestone"><div class="row"><code>${e(t.code)}</code>
   ${btn(t.title,'pick',t.id,'phase-title')}${badge(t.state)}
   <div class="push">${can('create')&&!ended(t)&&!['待审查','待验收'].includes(t.state)&&!paused(t)?btn('＋ 添加任务','phaseTask',t.id):''}</div></div>
   <p>${e(t.criteria)}</p><div class="row"><progress aria-label="已验收任务" max="${kids.length||1}" value="${done}"></progress><small>${done} / ${kids.length} 已验收</small></div>
   ${kids.map(taskRow).join('')||'<p class="muted">暂无可见任务卡</p>'}</article>`
 }).join('')||empty('尚无阶段卡','新建第一张阶段卡，随后添加阶段内任务。')}
 ${other.length?`<details class="milestone"><summary>其他顶层任务 · ${other.length}</summary>${other.map(taskRow).join('')}</details>`:''}
 </section>`
}

const headOf=r=>({version:r.versions.length,sha256:r.versions.at(-1)?.sha256??null})
const published=r=>r.drafts.find(d=>d.id===r.versions.at(-1)?.source)?.content||''
function editorTools(t){
 const tools=[]
 if(t.phase&&can('create')&&!ended(t)&&!paused(t)&&!['待审查','待验收'].includes(t.state))
  tools.push(btn('＋ 添加阶段任务','phaseTask',t.id))
 if(!paused(t)&&t.holder===s.me&&t.lease>Date.now()/1000&&t.state==='执行中'&&!t.remote){
  for(const name of t.writes||[]){
   const r=s.workspaces[t.parent]?.[name]
   if(r?.kind!=='text')continue
   tools.push(btn('编辑 · '+name,'editText',name))
   for(const draft of r.drafts.filter(d=>d.task===t.id&&d.epoch===t.epoch&&!d.obsolete&&['草稿','冲突'].includes(d.status)))
    tools.push(btn((draft.status==='冲突'?'重验':'合并')+' · '+name+' #'+draft.id,'mergeText',name+':'+draft.id))
  }
 }
 if(!paused(t)&&t.decider===s.me)for(const [name,r] of Object.entries(s.workspaces?.[t.id]||{})){
  if(r.kind==='text')for(const c of r.conflicts.filter(x=>!x.merged&&!x.obsolete))
   tools.push(btn('裁决冲突 · '+name+' #'+c.id,'resolveText',name+':'+c.id))
 }
 return tools.length?`<div class="actions editor-tools">${tools.join('')}</div>`:''
}
function editText(name){
 const t=current(),r=s.workspaces[t.parent][name],base=headOf(r),decision=effective(t)?.id??null
 dialog('编辑文本 · '+name,`<small>以 v${base.version} 为基线，保存后须单独合并。</small><label>草稿<textarea class="editor" name="content" maxlength="64000" required></textarea></label>`,async x=>{
   const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(x.content))
   const sha256=Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('')
   const out=await send('stage',{task:t.id,epoch:t.epoch,resource:name,base,decision,content:x.content,sha256})
   notice('已保存草稿 #'+out.draft+'，请核对后合并')
 })
 $('#form .editor').value=published(r)
}
function mergeText(id){
 const [name,index]=id.split(':'),t=current(),r=s.workspaces[t.parent][name],d=r.drafts[+index-1]
 const base=d.status==='冲突'?headOf(r):d.base,rule=r.conflicts.find(c=>c.draft===d.id)?.rulings.at(-1)
 dialog('确认合并 · '+name,`<small>当前 v${r.versions.length}　·　草稿 #${d.id}</small>
 <h2>当前文本</h2><p>${e(published(r)||'暂无')}</p><h2>分支草稿</h2><p>${e(d.content)}</p>
 ${rule?`<p>裁决采用${rule.choice==='draft'?'分支草稿':'当前文本'} · ${e(rule.reason)}</p>`:''}`,async()=>{
  const result=await send('merge',{task:t.id,epoch:t.epoch,resource:name,draft:d.id,sha256:d.sha256,base,decision:d.decision})
  notice(result.status==='冲突'?'检测到冲突，请由父卡决定者裁决后重验':'已合并至 v'+result.base.version)
 })
}
function resolveText(id){
 const [name,index]=id.split(':'),t=current(),r=s.workspaces[t.id][name],c=r.conflicts[+index-1]
 dialog('裁决冲突 · '+name,`<h2>当前文本</h2><p>${e(published(r))}</p><h2>分支草稿</h2><p>${e(r.drafts[c.draft-1].content)}</p>`+
  select('采用版本','choice',[['head','当前文本'],['draft','分支草稿']])+area('理由','reason'),
  x=>send('choose',{...x,task:t.id,resource:name,conflict:c.id,base:headOf(r)}))
}
const extraActions={
 addRoute,accountCall,
 cancelCall:id=>{
  const c=s.calls.find(x=>x.id===id)
  dialog('取消本次 CLI 进程','<p>只停止该调用启动的进程。远端执行情况未知时仍须核账。</p>',()=>runCommand('cancel_call',{task:c.task,id}))
 },
 retryExchange:id=>newExchange(id),
 openDelivery:id=>openDelivery(id),
 deleteMember:id=>{
  const epoch=s.members[id].host.epoch
  dialog('删除成员 · '+id,'<p>将从项目成员列表移除，关闭该身份的全部入口并清除运行绑定。历史留言、成果和签署记录保留，编号不能复用。</p>',
   ()=>send('member_delete',{actor:id,epoch}))
  $('#form .primary').textContent='确认删除'
 },
 bindAgent,probeAgent,disableAgent,newExchange,continueExchange,
 registerHost,issueHost,editText,mergeText,resolveText,
 revokeHost:id=>{
  const epoch=s.members[id].host.epoch
  dialog('撤销入口 · '+id,'<p>该身份将无法再读取或操作项目。正在执行的任务请核对未结动作后另行交接。</p>',()=>send('host_revoke',{actor:id,epoch}))
 },
 hideEntry:()=>$('#issued').close(),
 copyEntry:async()=>{
  const field=$('#issued input')
  try{await navigator.clipboard.writeText(field.value);$('[data-op=copyEntry]').textContent='已复制'}
  catch{field.focus();field.select();$('[data-op=copyEntry]').textContent='请按 Ctrl+C'}
 },
 phase:()=>create(true),phaseTask:id=>create(false,id),
 topic:x=>{term=term===x?'':x;render()},
 configureLibrary:()=>{
  const lib=s.library
  dialog('配置项目知识库',inputs('名称','name','',lib?.name||'项目知识库')+
   `<label>快捷分类（逗号分开）<input name="topics" value="${e((lib?.topics||[]).join('，'))}"></label>
   <small>名称和分类对项目成员可见，按正文或标签筛选当前任务。不改变知识的读取权限。</small>`+
   area('依据','reason'),x=>send('configure_library',{...x,topics:splitNames(x.topics),revision:lib?.revision||0}))
 },
 tagMemory:id=>{
  const k=s.knowledge.find(v=>v.id===+id)
  dialog('整理知识标签',`<label>标签（逗号分开，留空清除）<input name="tags" value="${e((k.tags||[]).join('，'))}"></label>`+
   area('整理依据','reason'),x=>send('index_memory',{id:k.id,task:k.task,revision:k.index_revision||0,tags:splitNames(x.tags),reason:x.reason}))
 }
}
connect()

const runCommand=(action,data,rid=crypto.randomUUID())=>api('runtime',{action,data,rid})
const scopeNames={input:'本人输入',thread:'定向线程',decision:'当前决定'}
function runtimePanel(){
 const total=Object.values(s.members).filter(m=>m.binding?.ready).length
 return `<section class="run-panel"><div class="row">
 <h2>Agent 配置</h2><small>${total} 个可接单</small>
 <div class="push actions">${s.connections?.length?btn('配置接入','addRoute'):''}${btn('＋ 添加 Agent','bindAgent','','primary')}${btn('双身份派发','newExchange')}</div></div>
 <small>宿主提供 ${s.routes.length} 条候选路径 · 发现路径不会创建身份。连接检查在本地进行，不发起付费探测。</small>
 <div class="actions">${s.routes.map(r=>`<span class="badge neutral">${e(r.name)} · ${e(r.kind)} · ${r.simulated?'离线模拟':'已发现'} · ${e(r.level)}</span>`).join('')}</div>
 ${Object.entries(s.exchanges).reverse().map(([id,x])=>{
 const t=s.tasks[id],last=s.calls.find(c=>c.id===x.pending)
 const state=t.paused||s.paused?'已暂停':t.state!=='执行中'?t.state:last?.status==='待核账'?'待核账':x.status
 return `<article class="run-row"><div class="row">${btn(id+' · '+t.title,'pick',id,'link')}
 <span class="badge ${x.simulated?'amber':'blue'}">${x.simulated?'离线模拟':'真实接入'}</span>
 <b>${e(x.a)} → ${e(x.b)} → ${e(x.a)}</b><span class="push">${e(state)}</span>
 ${t.frozen?btn('打开成果','openDelivery',id):''}
 ${last?.status==='已发送'&&last.adapter==='CLI'?btn('取消进程','cancelCall',last.id,'link red'):''}
 ${last&&['已发送','待核账'].includes(last.status)?btn('核账','accountCall',last.id):t.state==='执行中'&&x.step<x.rounds?btn('继续','continueExchange',id):''}</div>
 <details><summary>线程 ${x.thread?'#'+x.thread:'待建立'} · ${x.step}/${x.rounds} 步 · ${x.calls.length} 次调用</summary>
 ${s.calls.filter(c=>c.task===id).map(c=>`<p>${e(c.actor)} · ${e(c.adapter)} / ${e(c.driver)} · ${e(c.status)} · ${money(c.actual)}<br>
 <small>${e(c.id)}　收 ${c.incoming||'—'}　发 ${c.outgoing||'—'} · ${e(c.cost_basis||c.evidence)}</small><br>${e(c.output||c.reason)}</p>`).join('')}
 </details></article>`
 }).join('')}</section>`
}
function bindingCard(id,m){
 const b=m.binding,r=b.spec
 const last=s.calls.findLast(c=>c.actor===id&&c.route===r.name&&c.model===m.model&&c.received)
 const verified=last?.status==='已结算'&&last.output
 const state=!m.active?'未启用':b.busy?'执行中':b.ready?'可接单':b.available?'已检查':'已登记'
 return `<div class="binding"><div class="row"><span class="badge ${b.ready?'green':'neutral'}">${state}</span>
 <small>${r.simulated?'离线模拟':!b.available?'未验证':verified?'上次调用成功':'本机配置已检查，待实调'} · ${e(r.level)} ${r.level==='L0'?'人工查询':''}</small></div>
 <p>${e(r.name)} · v${e(r.version)} · ${e(r.destination)}<br>凭据引用 ${e(r.credential)} · ${e(r.group)} 组 / ${r.policy.slots} 槽</p>
 <small>${b.scope.map(v=>scopeNames[v]).join(' · ')}<br>${b.available?'连接证明至 '+stamp(b.proof.expires):e(b.proof?'请重新检查连接':b.diagnostic||'尚未检查连接')}</small>
 <div class="actions">${m.active?btn('检查连接','probeAgent',id,'primary'):''}${btn('编辑配置','bindAgent',id)}${m.authorized?btn('停用','disableAgent',id,'link red'):''}${btn('删除','deleteMember',id,'link red')}</div></div>`
}
function bindAgent(id){
 const m=s.members[id],b=m?.binding,epoch=m?.host?.epoch
 const routes=s.routes.filter(r=>!m||r.kind===m.adapter&&r.models.includes(m.model))
 if(!routes.length)throw Error('没有匹配型号及接入方式的宿主档案，请核对宿主或新建身份')
 const rid=crypto.randomUUID()
 dialog(id?'编辑运行配置 · '+id:'添加 Agent',`<label>稳定身份编号<input name="actor" required maxlength="64" ${id?'readonly':''} value="${e(id)}" placeholder="例如 picker-A"></label>`+
 select('受信路径','route',routes.map(r=>[r.name,r.name+' · '+r.kind+(r.simulated?' · 离线模拟':'')]))+
 '<div id="routeInfo"></div><b>允许读取</b>'+
 Object.entries(scopeNames).map(([k,v])=>`<label class="check"><input type="checkbox" name="${k}" ${(b?.scope||['input','thread']).includes(k)?'checked':''}>${v}</label>`).join('')+
 '<label>自保存起有效（小时）<input type="number" name="hours" required min="1" max="8760" value="8"></label>'+
 (id?'<small>保存将使旧入口和连接证明失效。换型号或接入方式请先停用旧身份，再另建身份。</small>':'')+
 (m&&!b?'<label class="check"><input type="checkbox" name="transfer" required>关闭原宿主入口并交接给运行配置</label>':''),async x=>{
 const r=routes.find(v=>v.name===x.route)
 await runCommand('bind_agent',{actor:x.actor,epoch,route:r.name,revision:r.revision,model:x.model,seconds:+x.hours*3600,
 scope:Object.keys(scopeNames).filter(k=>x[k]),transfer:!!x.transfer,external:!!x.external,paid:!!x.paid},rid)
 notice('配置已保存，请检查连接')
 })
 const choice=$('#form [name=route]')
 if(b&&routes.some(r=>r.name===b.spec.name))choice.value=b.spec.name
 choice.onchange=()=>{
  const r=routes.find(v=>v.name===choice.value)
  $('#routeInfo').innerHTML=select('模型','model',(m?[m.model]:r.models).map(k=>[k,k]))+
  `<p>凭据引用 ${e(r.credential)} · 目的地 ${e(r.destination)}<br>共享组 ${e(r.group)} / ${r.policy.slots} 槽 · 单次上限 ${money(r.bound)}</p>`+
  (r.profile?`<p>${e(r.profile.protocol)} · v${e(r.version)} · ${r.profile.timeout} 秒<br>${e(r.profile.target)}<br>${e(r.profile.billing)}</p>`:'')+
  (r.simulated?'':'<label class="check"><input type="checkbox" name="external" required>允许向上述目的地发送所选内容</label>')+
  (r.bound?'<label class="check"><input type="checkbox" name="paid" required>批准该单次费用上限</label>':'')
 }
 choice.onchange()
}
async function probeAgent(id){
 const result=await runCommand('check_agent',{actor:id,epoch:s.members[id].host.epoch})
 notice(result.diagnostic)
 await refresh(true)
}
function disableAgent(id){
 const epoch=s.members[id].host.epoch
 dialog('停用 · '+id,'<p>停止后续执行，保留原任务与调用。已发送的请求仍须核账。</p>',
 ()=>runCommand('disable_agent',{actor:id,epoch}))
}
async function continueExchange(task){
 notice((await runCommand('continue',{task})).status)
 await refresh(true)
}
function newExchange(retry){
 const previous=retry&&s.exchanges[retry],task=s.tasks[retry]
 const ids=previous?[previous.a,previous.b]:Object.keys(s.members).filter(id=>s.members[id].binding?.ready)
 if(ids.length<2)throw Error('请先添加并检查两个可接单的身份，授权本人输入与定向线程')
 const items=ids.map(id=>[id,id+' · '+s.members[id].binding.spec.name])
 const rid=crypto.randomUUID()
 dialog(previous?'修改并重交 · '+retry:'双身份派发',(previous?`<p class="amber">退回原因 · ${e(task.reason)}。重新调用计入原任务总预算。</p>`:'')+`<small>一次启动，按提问、答复、交付顺序自动处理。双方只收到自己的输入、定向留言及获准的决定。</small>`+
 inputs('任务名称','title','','合成出库单核对')+
 select('A · 提问并交付','a',items)+area('仅 A 可读的输入','inputA')+
 select('B · 答复 A','b',[...items.slice(1),items[0]])+area('仅 B 可读的输入','inputB')+
 '<div class="run-fields"><label>预算（微元）<input name="budget" type="number" min="0" required value="0"></label><label>最多步数<input name="rounds" type="number" min="1" max="3" value="3" required></label><label>截止（分钟）<input name="minutes" type="number" min="1" max="1440" value="10" required></label></div><p id="dispatchInfo"></p>',async x=>{
 const {a,b}=x,simulated=s.members[a].binding.spec.simulated
 const result=await runCommand('exchange_create',{a,b,title:x.title,inputA:x.inputA,inputB:x.inputB,simulated,
 retry:retry||undefined,frozen:task?.frozen,epoch:task?.epoch,
 epochs:{[a]:s.members[a].host.epoch,[b]:s.members[b].host.epoch},budget:+x.budget,rounds:+x.rounds,seconds:+x.minutes*60},rid)
 notice(result.status)
 })
 const form=$('#form').elements
 form.inputA.value='3 箱，另有 2 件散件'
 form.inputB.value='每箱 8 件，规则 v1'
 if(previous){
  form.title.value=task.title; form.title.readOnly=true
  form.budget.value=task.cap;form.budget.readOnly=true
  form.a.options.length=1;form.b.options.length=1
  form.inputA.value=previous.inputs[previous.a];form.inputB.value=previous.inputs[previous.b]
 }
 const preview=()=>{
  const specs=[form.a.value,form.b.value].map(id=>s.members[id].binding.spec)
  $('#dispatchInfo').textContent=specs.every(r=>r.simulated)?'离线模拟 · 合成出库单 · 不外发，不计费':
   '确认后将向 '+specs.map(r=>(r.profile?.target||r.destination)+'（单次上限 '+money(r.bound)+'）').join('、')+' 发送对应输入、线程来信及已授权决定。CLI 订阅积分另外计量。'
 }
 form.a.onchange=form.b.onchange=preview
 preview()
}

function exchangeEvidence(t){
 const x=s.exchanges?.[t.id]
 if(!x)return ''
 return `<section><h2>双身份成果</h2>
 <p>${e(x.a)} 提问与交付 · ${e(x.b)} 答复</p>
 <small>审查与最终验收 · ${e(t.reviewer)}（人）</small>
 <p>${x.simulated?'离线模拟':'真实接入'} · ${e(t.state==='执行中'?x.status:t.state)}</p>
 ${btn(t.frozen?'打开冻结成果':'查看调用证据','openDelivery',t.id)}
 ${t.state==='退回'?btn('修改并重交','retryExchange',t.id):''}</section>`
}
function openDelivery(id){
 const t=s.tasks[id],x=s.exchanges[id]
 const version=v=>`<h3>v${v.version} · 线程 #${v.thread||'待建立'}</h3>
 <p class="delivery-text">${e(v.submission||'尚未生成完整成果')}</p>
 <small>冻结摘要　${e(v.frozen||'尚未冻结')}<br>决定　${e(v.decision||'无')}</small>
 ${v.calls.map(cid=>{
 const c=s.calls.find(r=>r.id===cid)
 if(!c)return ''
 return `<article class="run-row"><b>${e(c.actor)} · ${['提问','答复','交付'][c.step]}</b>
 <span class="badge neutral">${e(c.adapter)} / ${e(c.route)} · ${e(c.destination)}</span>
 <p>${e(c.output||c.reason||c.status)}</p>
 <small>收 #${c.incoming||'—'}　发 #${c.outgoing||'—'}　${e(c.status)} · 预留 ${money(c.bound)} · 实付 ${money(c.actual)}<br>
 依据　${e(c.evidence||c.cost_basis||(c.simulated?'离线模拟':'待核实'))} · 用量 ${e(c.usage?.tokens??'未知')} tokens<br>
 请求 ${e(c.model)} · 回执型号 ${e(c.observed||'未知')} · 服务端型号未独立核实<br>
 会话 ${e(c.execution_session||c.session)}<br>调用 ${e(cid)} · 回执 ${e(c.receipt||'本地记录')}<br>
 授权 ${e(c.scope?.join('、'))} · ${e(c.version)} / 代次 ${c.epoch}</small></article>`
 }).join('')}`
 dialog('成果与证据 · '+id,`<div class="delivery"><p>${x.simulated?'离线模拟':'真实接入'} · ${e(t.state)} · 审查及最终验收由 ${e(t.reviewer)}（人）执行</p>
 ${version({...t,decision:t.current,thread:x.thread,calls:x.calls})}
 ${t.history.filter(h=>h.calls).map(h=>`<details><summary>已退回 v${h.version} · ${e(h.reason)}</summary>${version(h)}</details>`).join('')}</div>`,async()=>{})
 $('#form .primary').textContent='关闭'
 $('#form [data-op=close]').hidden=true
}


function addRoute(){
 const choices=s.connections
 const rid=crypto.randomUUID()
 dialog('配置接入',select('受信宿主批准的程序或服务','name',choices.map(r=>[r.name,r.kind+' · '+r.name]))+
 '<div id="connectionSettings"></div><label>超时（秒）<input type="number" required min="1" max="600" name="timeout" value="120"></label>',async x=>{
 const rule=choices.find(r=>r.name===x.name)
 const result=await runCommand('add_route',{name:x.name,target:x.target,credential:x.credential,revision:rule.revision,
 model:x.model,stream:!!x.stream,timeout:+x.timeout,bound:+x.bound},rid)
 notice('路径已保存，请在添加 Agent 时选择 '+result.route)
 })
 const choice=$('#form [name=name]')
 choice.onchange=()=>{
  const r=choices.find(v=>v.name===choice.value)
  $('#connectionSettings').innerHTML=`<label>${r.kind==='CLI'?'程序位置':'Chat Completions 地址'}<input required name="target" value="${e(r.target)}"></label>`+
   (r.models.length?select('请求型号','model',r.models.map(k=>[k,k])):inputs('已知型号','model','手动输入服务支持的型号'))+
   `<label>凭据引用（宿主提供）<input readonly name="credential" value="${e(r.credential)}"></label>
   <label>宿主核准的单次上限（微元）<input type="number" name="bound" readonly value="${r.bound}"></label>`+
   (r.kind==='API'?'<label class="check"><input type="checkbox" name="stream">使用 SSE 流式响应</label><small>保存只校验本地配置。仅可使用已批准地址和凭据组合。</small>':
   '<small>首次使用请在 CLI 官方入口登录，再确认订阅可用。保存时仅检查程序版本与非交互参数。运行时使用已登录账号，消耗订阅积分。</small>')
 }
 choice.onchange()
}
function accountCall(id){
 const c=s.calls.find(row=>row.id===id)
 const options=[['失败','已确认失败'],['未执行','已确认未执行']]
 if(c.pending_output)options.unshift(['成功','已核实完整原始输出'])
 dialog('核对原调用',`<p>${e(id)} · ${e(c.reason||c.status)}。请先核实供应商凭据，未知时取消。</p>`+
 select('原请求结果','outcome',options)+`<label>实际费用（微元）<input name="actual" type="number" min="0" max="${c.bound}" required></label>`+
 area('脱敏核账依据','evidence'),x=>runCommand('account',{task:c.task,id,actual:+x.actual,outcome:x.outcome,evidence:x.evidence}))
}
