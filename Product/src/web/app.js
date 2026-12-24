const $=s=>document.querySelector(s)
const token=location.hash.slice(1)||sessionStorage.getItem('agentboard')
if(token)sessionStorage.setItem('agentboard',token)
history.replaceState(null,'','/')
let s,selected,tab=0,view=0,filter='',timer
const e=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const paths=['M3 4h7v7H3z M14 4h7v4h-7z M3 15h7v5H3z M14 12h7v8h-7z','M3 4h18v16H3z M3 6l9 7 9-7','M5 3h14v18H5z M8 8h8 M8 12h5 M9 16l2 2 5-5','M3 20h18 M5 16V9 M12 16V4 M19 16v-5','M3 7l9-4 9 4v12H3z M8 11h8 M8 15h5']
const icon=i=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[i]}"/></svg>`
const btn=(label,action,id='',cls='')=>`<button type="button" class="${cls}" data-op="${action}" data-id="${e(id)}">${e(label)}</button>`
const tag=x=>`<span class="tag ${['执行中','已完成','一致','确认','通过'].includes(x)?'green':['已阻塞','退回','等待处理','拒绝','已替换','缺失或越界'].includes(x)?'amber':''}">${e(x)}</span>`
const money=x=>x==null?'未设':('¥'+(x/1e6).toLocaleString('zh-CN',{maximumFractionDigits:6}))
const date=n=>new Date(n*1000).toLocaleString('zh-CN',{hour12:false})
const notice=x=>{clearTimeout(timer);$('#toast').textContent=x;$('#toast').hidden=false;timer=setTimeout(()=>$('#toast').hidden=true,4000)}
const current=()=>s.tasks[selected]
async function api(path,body){
 const res=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
 const r=await res.json()
 if(!res.ok)throw Error(r.error)
 return r
}
const send=(action,data={})=>api('cmd',{action,data,rid:crypto.randomUUID()})
async function refresh(){
 const data=await api('board')
 if(s&&data.revision<s.revision)return
 s=data
 if(!current())selected=Object.keys(s.tasks).at(-1)
 render()
}
const empty=(title,sub='',extra='')=>`<div class="empty">${icon(4)}<h2>${title}</h2><p>${sub}</p>${extra}</div>`
const inputs=(label,k,placeholder='',value='',type='text')=>`<label>${label}<input required name="${k}" type="${type}" placeholder="${e(placeholder)}" value="${e(value)}"></label>`
const area=(label,key='body')=>`<label>${label}<textarea name="${key}" required maxlength="4000"></textarea></label>`
const select=(label,key,items)=>`<label>${label}<select name="${key}">${items.map(([k,v])=>`<option value="${e(k)}">${e(v)}</option>`).join('')}</select></label>`
const options=ids=>ids.map(id=>[id,id==='owner'?'我 · 项目负责人':id])
function dialog(title,html,save){
 $('#form').innerHTML=`<h2>${e(title)}</h2>${html}<p class="bad" id="problem"></p><div class="actions">${btn('取消','close')}<button class="primary">确认</button></div>`
 $('#form').onsubmit=async ev=>{
   ev.preventDefault()
   const b=ev.submitter;b.disabled=true
   try{await save(Object.fromEntries(new FormData(ev.target)));$('#modal').close();await refresh()}
   catch(ex){$('#problem').textContent=ex.message}
   finally{b.disabled=false}
 }
 $('#modal').showModal()
}
function compose(t,reply){
 dialog(reply?'回复留言':'发送定向留言',select('收件人','to',options(reply?[reply.sender]:t.members))+area('内容')+'<label class="check"><input type="checkbox" name="question">交给收件人处理并标记解决</label>',
   x=>send('post',{...x,task:t.id,reply:reply?.id}))
}
function create(){
 const tasks=[['','无'],...Object.values(s.tasks).map(t=>[t.id,t.id+' '+t.title])]
 dialog('新建任务',inputs('任务名称','title','例如 核对接口单位')+area('验收条件','criteria')+
 select('父任务','parent',tasks)+select('前置任务','dep',tasks)+
 inputs('预计工时（分钟）','minutes','','20','number')+
 `<details><summary>执行与复核</summary>${select('执行者','executor',options(Object.keys(s.members)))}${select('决定者','decider',options(Object.keys(s.members)))}${select('复核者','reviewer',options(Object.keys(s.members)))}<label class="check"><input type="checkbox" name="independent">必须由不同身份复核</label><small>单人模式允许自检。强制复核缺人时，任务会进入等待。</small></details>`,
 async x=>{
   const out=await send('create',{...x,executors:[x.executor],independent:!!x.independent,depends:x.dep?[x.dep]:[],
     jobs:[{job:'J1',minutes:Number(x.minutes),write:'默认工作区',after:[]}]})
   selected=out.task;tab=view=0;filter=''
 })
}
function messages(items){
 return [...items].sort((a,b)=>a.thread-b.thread||a.id-b.id).map(m=>`<div class="entry">
 <div class="spread"><b>${e(m.task)} · 线程 ${m.thread} / #${m.id}${m.reply?' ↳ '+m.reply:''}</b>${tag(['入库','送达','处理','确认'][m.stage])}</div>
 <small>${e(m.sender)} → ${e(m.to)} · ${date(m.at)}</small><p>${e(m.body)}</p>
 ${m.assignee?tag(m.resolved?'已解决':'待解决 · '+m.assignee):''}
 <div class="actions">${btn('回复','reply',m.id)}
 ${m.to===s.me&&m.stage<3?btn(['确认送达','标为已处理','确认已读'][m.stage],'receipt',m.id,'primary'):''}
 ${m.assignee===s.me&&!m.resolved&&m.stage>=2?btn('解决问题','resolve',m.id):''}</div></div>`).join('')||empty('还没有留言','发送一条定向消息，开始这个任务的讨论。')
}
function decisions(t){
 const ps=s.proposals.filter(p=>!t||p.task===t.id)
 return (t?btn('＋ 提出方案','propose','','primary'):'')+ps.slice().reverse().map(p=>{
  const a=s.tasks[p.task],d=s.decisions.find(x=>x.proposal===p.id)
  return `<div class="entry"><div class="spread"><b>${p.task} · ${d?d.id+' / v'+d.version:'提案 #'+p.id}</b>${tag(d?(a.current===d.id?'当前生效':'已替代'):p.status)}</div>
  <p>${e(p.body)}</p><small>提出 ${e(p.by)} ${p.signature?' · 裁决 '+e(p.signature.id)+' · '+date(p.signature.at):''}</small>
  ${d?`<p class="muted">知识 #${s.knowledge.find(k=>k.source===d.id)?.id} · 适用 ${d.task} · 成果 ${s.files.filter(f=>f.decision===d.id).map(f=>e(f.path)).join('、')||'尚未登记'}</p>`:''}
  <div class="actions">${p.status==='提案'&&a.decider===s.me?btn('批准','approve',p.id,'primary')+btn('驳回','reject',p.id):''}${!t?btn('查看任务','pick',p.task):''}</div></div>`
 }).join('')+(ps.length?'':empty('等待提案','经指定决定者批准的方案会同步到知识库。'))
}
function costs(t){
 const calls=s.calls.filter(c=>!t||c.task===t.id), used=calls.reduce((n,c)=>n+(c.actual||0),0)
 return `<div class="spread"><b>${t?'任务':'项目'}限额 ${money((t||s).cap)}</b><span>已结算 ${money(used)}</span></div>
 <div class="actions">${btn('设置限额','limit',t?.id||'')}${btn((t||s).paused?'恢复派发':'暂停派发','pause',t?.id||'')}</div>
 <p class="muted">任务与项目同时设限时取剩余较小值。未设限额或费用未知时停派。</p>`+
 calls.slice().reverse().map(c=>`<div class="entry">${tag(c.status)} ${e(c.task)} · ${e(c.actor)}　上界 ${c.bound==null?'未知':money(c.bound)} / 实际 ${c.actual==null?'未结算':money(c.actual)} ${e(c.reason)}</div>`).join('')
}
const ops={claim:'认领任务',review:'审查通过',accept:'验收完成',return:'退回',reopen:'重新评估',block:'阻塞',cancel:'取消任务',submit:'提交审查',progress:'更新进度',file:'登记文件',propose:'提出方案'}
function detail(t){
 const cards=Object.values(s.tasks)
 const states={'待认领':['claim','override'],'执行中':['submit','progress','block','reopen'],'待审查':['review','return'],'待验收':['accept','return'],'已阻塞':['reopen'],'等待处理':['reopen'],'退回':['reopen']}
 const controls=states[t.state]||[]
 const plan=t.plan
 const history=s.events.filter(z=>z.task===t.id)
 const children=cards.filter(x=>x.parent===t.id)
 const desc=`
 <p>${e(t.criteria)}</p>
 <div class="note"><div class="spread"><b>协作建议 · ${e(plan.mode)}</b><small>M07-1.0</small></div>
 预计 ${plan.minutes??'—'} 分钟　当前 ${e(t.mode)}
 <details><summary>比较候选方案</summary>${plan.candidates.map(x=>`<p>${x.mode}　${x.minutes??'—'} 分钟 · ${x.cost??'—'} 点　${e(x.reasons.join('，')||'推荐')}</p>`).join('')}</details></div>
 <h3>执行进度</h3><p>${e(t.progress)} ${e(t.reason)}</p>
 <p class="muted">执行 ${e(t.holder||t.executors.join('、'))} · 决定 ${e(t.decider)} · 复核 ${e(t.reviewer)} · 版本 ${t.version}</p>
 <small>${e(t.basis)}</small>
 ${t.parent?`<p>父任务 ${btn(t.parent,'pick',t.parent)}</p>`:''}
 ${t.depends.length?`<p>前置 ${t.depends.map(k=>btn(k,'pick',k)).join('')}</p>`:''}
 ${children.map(x=>`<p>子任务 ${btn(x.title,'pick',x.id)} ${tag(x.state)}</p>`).join('')}
 ${t.submission?`<h3>提交内容</h3><p>${e(t.submission)}</p>`:''}
 ${t.signatures.map(x=>`<p class="muted">${e(x.id)} · ${e(ops[x.action])} · ${e(x.reason)}</p>`).join('')}
 <div class="actions">${controls.map((v,i)=>btn(ops[v]||'改选方式',v,'',i?'':'primary')).join('')}${states[t.state]?btn('取消任务','cancel','','danger'):''}</div>`
 const files=(t.state==='执行中'?btn('登记文件','file','','primary'):'')+s.files.filter(f=>f.task===t.id).map(f=>`<div class="entry">${tag(f.integrity)} <b>${e(f.path)}</b><p class="muted">${e(f.author)} · v${f.version} · ${e(f.decision||'无决定')} · ${e(f.source)}</p><p class="code">${f.sha256}</p></div>`).join('')
 const body=[()=>desc,()=>btn('＋ 写留言','post','','primary')+messages(s.messages.filter(m=>m.task===t.id)),()=>decisions(t),()=>files||empty('暂无文件'),()=>costs(t),()=>history.reverse().map(x=>`<div class="entry"><small>#${x.seq} · ${date(x.at)} · ${e(x.actor)}</small><p>${e(ops[x.action]||x.action)}　${e(x.detail.reason||x.detail.result.state||x.detail.result.stage)}</p></div>`).join('')][tab]()
 return `<div class="spread"><small>${t.id} · ${date(t.created)}</small>${tag(t.state)}</div><h2>${e(t.title)}</h2>
 <div class="tabs">${['概览','留言','决定','成果','费用','记录'].map((x,i)=>btn(x,'tab',i,i===tab?'on':'')).join('')}</div>${body}`
}
function render(){
 const tasks=Object.values(s.tasks).reverse(), inbox=s.messages.filter(m=>m.to===s.me)
 const pending=inbox.filter(m=>m.stage<3||m.assignee&&!m.resolved).length
 const nav=['任务工作台','收件箱','决定与知识','费用与派发']
 const stats=[['全部任务',tasks.length],['执行中',tasks.filter(t=>t.state==='执行中').length],['待审查 / 验收',tasks.filter(t=>['待审查','待验收'].includes(t.state)).length],['已结算费用',money(s.calls.reduce((n,x)=>n+(x.actual||0),0))]]
 const list=tasks.filter(t=>!filter||t.state===filter)
 const board=tasks.length?`<div class="layout"><div class="box list"><select id="filter" aria-label="按状态筛选"><option value="">所有状态</option>${[...new Set(tasks.map(x=>x.state))].map(st=>`<option ${st===filter?'selected':''}>${st}</option>`).join('')}</select>
 ${list.map(t=>`<button class="task ${selected===t.id?'active':''}" data-op="pick" data-id="${t.id}"><span class="spread"><small>${t.id}</small>${tag(t.state)}</span><b>${e(t.title)}</b><small>${e(t.progress)} · ${e(t.mode)}</small></button>`).join('')}</div>
 <div class="box">${detail(current())}</div></div>`:empty('创建第一张任务卡','写下目标和验收条件，即可领取任务、讨论方案和核对成果。',btn('＋ 新建任务','create','','primary'))
 $('#app').innerHTML=`<aside><div class="logo">${icon(0)}<div>同页<small>AGENT BOARD</small></div></div>
 ${nav.map((x,i)=>`<button data-op="view" data-id="${i}" class="${view===i?'on':''}">${icon(i)}${x} ${i===1&&pending?pending:''}</button>`).join('')}
 <footer>本机工作区<br><small>SQLite · 本地保存</small></footer></aside>
 <main><header><b>${icon(4)}　${e(s.title)}</b><span>${s.paused?tag('已暂停'):tag('本机运行')}　${s.online.length} 个身份在线　${btn('刷新','refresh')}</span></header>
 <div class="spread"><h1>${nav[view]}</h1>${!view&&tasks.length?btn('＋ 新建任务','create','','primary'):''}</div>
 <div class="metrics">${stats.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('')}</div>
 ${view?`<div class="box">${view===1?`<h2>待处理 ${pending}</h2><small>连续已读至 #${s.cursor}</small>`+messages(inbox):view===2?decisions():costs()}</div>`:board}</main>`
 const drop=$('#filter')
 if(drop)drop.onchange=()=>{filter=drop.value;selected=tasks.find(t=>!filter||t.state===filter)?.id;render()}
}
document.addEventListener('click',async ev=>{
 const button=ev.target.closest('[data-op]')
 if(!button)return
 const {op,id}=button.dataset,t=current(),base={task:t?.id,epoch:t?.epoch,frozen:t?.frozen}
 try{
  if(op==='close')return $('#modal').close()
  if(op==='view'){view=+id;return render()}
  if(op==='tab'){tab=+id;return render()}
  if(op==='pick'){selected=id;view=tab=0;return render()}
  if(op==='create')return create()
  if(op==='post')return compose(t)
  if(op==='refresh')return await refresh()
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
  else {
   let form=['submit','progress','propose'].includes(op)?area('内容'):area('依据或原因','reason')
   if(op==='file')form=inputs('项目内相对路径','path','Workflow/成果.txt')+inputs('文件来源','source')
   if(op==='override')form=select('选择合规方式','mode',t.plan.candidates.filter(x=>x.minutes!==null&&x.cost<=t.effort&&x.minutes<=t.deadline).map(x=>[x.mode,x.mode]))+form
   return dialog(ops[op]||'改选方式',form,x=>send(op,{...base,...x}))
  }
  await refresh()
 }catch(ex){notice(ex.message)}
})
async function connect(){
 try{
  await send('heartbeat')
  await refresh()
  setInterval(()=>send('heartbeat').catch(()=>notice('等待本地服务恢复')),20000)
  while(true){
   try{
    const data=await api('board?wait='+s.revision)
    if(data.revision>s.revision){s=data;filter='';if(!current()) selected=Object.keys(s.tasks).at(-1);render()}
   }catch{await new Promise(r=>setTimeout(r,3000))}
  }
 }catch(ex){$('#app').textContent=ex.message}
}
connect()
