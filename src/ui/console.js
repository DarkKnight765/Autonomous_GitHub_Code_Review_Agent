'use strict'
const $ = id => document.getElementById(id)
const el = (name, content, cls='') => {
  const node=document.createElement(name)
  if(content!=null) node.textContent=content
  node.className=cls
  return node
}
let data
async function put(path,body){
  const r=await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  if(!r.ok) throw Error('Could not save. Refresh the page and try again.')
  return r.json()
}
function showError(err){$('message').textContent=err.message}
function review(row){
  const d=el('details'), s=el('summary'), line=el('span',null,'summary')
  line.append(el('strong','#'+row.pr+' · '+row.head.slice(0,8)),el('span',row.status,'badge '+row.status),
    el('small',row.score?row.score+'/10 · '+row.findings.length+' findings':'Attempt '+row.attempts))
  s.append(line,el('small',new Date(row.created*1000).toLocaleString()+' · '+(row.duration??'–')+' s'))
  d.append(s)
  const link=el('a','Open pull request ↗')
  link.href='https://github.com/'+row.repo+'/pull/'+row.pr
  d.append(el('p',[row.error,(row.models||[]).join(', '),row.profile,(row.tokens_in||0)+' input tokens',
    (row.tokens_out||0)+' output tokens',(row.cached||0)+' cache hits',row.index?.unavailable?'Context unavailable':row.index?.files?row.index.files+' files indexed ('+row.index.reused+' reused)':'',
    row.estimated_usd!=null?'Est. $'+row.estimated_usd.toFixed(5):''].filter(Boolean).join(' · ')),link)
  ;(row.findings||[]).forEach((f,i)=>{
    const a=el('article')
    a.append(el('small',f.file+':'+f.line+' · '+f.severity+' · '+(f.reviewer||f.category)),el('div',f.title))
    const labels={confirmed:'Correct',false_positive:'False positive',dismissed:'Dismiss'}
    if(f.vote==='accepted') labels.accepted='Helpful'
    for(const [vote,label] of Object.entries(labels)){
      const b=el('button',label)
      b.setAttribute('aria-pressed',String(f.vote===vote))
      b.onclick=async()=>{
        try{
          for(const item of a.querySelectorAll('button')) item.disabled=true
          const r=await put('/api/reviews/'+row.id+'/'+i,{vote:f.vote===vote?'unrated':vote})
          f.vote=r.vote
          for(const item of a.querySelectorAll('button')) item.setAttribute('aria-pressed',String(item===b && r.vote===vote))
          $('message').textContent='Feedback saved.'
          updateAccuracy()
        }catch(err){showError(err)}
        finally{for(const item of a.querySelectorAll('button')) item.disabled=false}
      }
      a.append(b)
    }
    d.append(a)
  })
  return d
}
function accuracyCounts(rows,repo){
  const findings=rows.filter(r=>r.repo===repo && r.status==='done').flatMap(r=>r.findings||[])
  const correct=findings.filter(f=>f.vote==='confirmed').length
  const wrong=findings.filter(f=>f.vote==='false_positive').length
  return {correct,wrong,total:findings.length,judged:correct+wrong}
}
function updateAccuracy(){
  const {correct,wrong,total,judged}=accuracyCounts(data.rows,$('repo').value)
  const panel=$('accuracy')
  panel.replaceChildren(el('small','Marked false among rated findings'),
    el('b',judged?(100*wrong/judged).toFixed(1)+'%':'No ratings yet'),
    el('div',correct+' correct · '+wrong+' false'),
    el('small',judged+' of '+total+' findings rated in this history'))
  const bar=el('div',null,'rating-slots')
  const slots=Math.min(50,total)
  for(let i=0;i<slots;i++){
    const mid=(i+0.5)*total/slots
    bar.append(el('span',null,mid<correct?'right':mid<judged?'wrong':''))
  }
  if(total) panel.append(bar)
  panel.append(el('small','Only Correct and False positive count. Dismiss skips a finding.'))
}
function render(){
  updateAccuracy()
  const rows=data.rows.filter(r=>r.repo===$('repo').value)
  const completed=rows.filter(r=>r.status==='done')
  const scored=completed.filter(r=>Number.isFinite(r.score))
  const sum=fn=>completed.reduce((total,r)=>total+fn(r),0)
  const metrics=[['Reviewed commits',completed.length],['Findings',sum(r=>r.findings.length)],
    ['Average score',scored.length?(sum(r=>r.score||0)/scored.length).toFixed(1)+'/10':'–'],
    ['Model tokens',sum(r=>r.tokens_in+r.tokens_out).toLocaleString()]]
  $('metrics').replaceChildren(...metrics.map(([name,value])=>{
    const m=el('div',null,'panel');m.append(el('small',name),el('b',value));return m
  }))
  const filtered=rows.filter(r=>!$('filter').value||r.status===$('filter').value)
  $('history').replaceChildren(...filtered.map(review))
  if(!filtered.length) $('history').append(el('div','No reviews for this selection.','panel'))
  const trend=$('trend'),points=scored.slice(0,15).reverse()
  trend.replaceChildren(el('small',points.length?'Latest '+points.length+' reviews · oldest first':'No scores yet'))
  if(points.length){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
    svg.setAttribute('viewBox','0 0 300 90')
    points.forEach((r,i)=>{
      const bar=document.createElementNS(svg.namespaceURI,'rect'),step=300/points.length
      for(const [k,v] of Object.entries({x:i*step+1,y:90-r.score*8,width:Math.min(22,step-3),height:r.score*8,rx:3,fill:'#80eecc'}))bar.setAttribute(k,v)
      const title=document.createElementNS(svg.namespaceURI,'title');title.textContent='#'+r.pr+' · '+r.score+'/10';bar.append(title);svg.append(bar)
    });trend.prepend(svg)
  }
}
function rules(){
  const conf=data.rules[$('repo').value], fields=$('rules').elements
  fields.min_severity.value=conf.min_severity||'low'
  fields.guidance.value=conf.guidance||''
  fields.include_suggestions.checked=!!conf.include_suggestions
}
$('rules').onsubmit=async e=>{
  e.preventDefault()
  const fields=e.target.elements,repo=$('repo').value
  try{
    data.rules[repo]=await put('/api/rules/'+repo,{min_severity:fields.min_severity.value,
      guidance:fields.guidance.value,include_suggestions:fields.include_suggestions.checked})
    $('message').textContent='Rules saved for the next review.'
  }catch(err){showError(err)}
}
async function load(){
  const r=await fetch('/api/reviews')
  if([401,503].includes(r.status)){
    $('welcome').hidden=false
    $('logout').hidden=$('console').hidden=$('reload').hidden=true
    if(r.status===503) $('message').textContent='GitHub login has not been configured on this instance.'
    return
  }
  if(!r.ok) throw Error('Could not load reviews.')
  data=await r.json()
  $('welcome').hidden=true
  $('console').hidden=$('logout').hidden=$('reload').hidden=false
  $('provider').textContent='GROQ   /   '+data.model
  const current=$('repo').value
  $('repo').replaceChildren(...Object.keys(data.rules).map(repo=>el('option',repo)))
  if(current in data.rules) $('repo').value=current
  if(data.install){$('install').href=data.install;$('install').hidden=false}
  $('message').textContent=''
  rules();render()
}
$('repo').onchange=()=>{rules();render()}
$('filter').onchange=render
$('reload').onclick=()=>load().catch(showError)
load().catch(showError)
