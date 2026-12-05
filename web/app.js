import {renderProviders} from './providers.mjs';
import {applyReview,reviewSummary} from './review.mjs';
import {setupAccounts,boot,expired,currentUser,loadAccount,loadAdmin} from './account.mjs';
'use strict';
const $=id=>document.getElementById(id);
let course=null,result=null,strategy='coverage',busy=false,cardProposal=null,modelSettings=[];
function node(tag,text,cls){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}
function notice(text,error=false){$('notice').hidden=!text;$('notice').textContent=text;$('notice').className='notice'+(error?' error':'');}
let selectedIds = new Set(), pointOffset = 0, editingLibrary = false, libraryDirty = false;
function statBox(value,label,cls){const box=node('div',undefined,'stat'+(cls?' '+cls:''));box.append(node('strong',String(value)),node('span',label));return box;}
const cardStatus={pending:'待核对',confirmed:'已确认',disabled:'停用出题'};
let readerFocus=new Set();
function markLibrary(dirty){libraryDirty=dirty;const el=$('library-save-state');el.hidden=!course?.library;el.textContent=dirty?'有未保存的修改':'已保存';el.className='badge '+(dirty?'warn':'saved');}
function confirmDiscard(){return !libraryDirty||confirm('当前课件有未保存的整理修改，打开其他课件后这些修改将丢失。确定继续吗？');}
function chosen(){return (course?.points || []).filter(p => selectedIds.has(p.id)).map(p => p.id);}
function invalidate(){const n=chosen().length;$('generate').disabled=!n;result=null;$('results').hidden=true;$('result-empty').hidden=false;$('selected').textContent=`已选 ${n}`;describeSettings();updateSteps();}
const optionTitle=select=>select.selectedOptions[0]?.text.split(' · ')[0]||'';
function renderChoices(id){const select=$(id),group=document.querySelector(`[data-choices="${id}"]`);group.replaceChildren(...[...select.options].map(o=>{const [title,note]=o.text.split(' · '),b=node('button',undefined,'choice');b.type='button';b.dataset.value=o.value;b.append(node('b',title),node('small',o.dataset.note||note||''));b.addEventListener('click',()=>{if(select.value===o.value)return;select.value=o.value;select.dispatchEvent(new Event('change'));});return b;}));syncChoices();}
function syncChoices(){for(const group of document.querySelectorAll('[data-choices]')){const value=$(group.dataset.choices).value;for(const b of group.children)b.setAttribute('aria-pressed',String(b.dataset.value===value));}}
function describeSettings(){syncPaperControls();syncChoices();const n=chosen().length,provider=$('model-provider').value,model=$('model-choice').value;$('provider-hint').textContent=provider?'把所选知识点的原文片段发送给该服务商，可能产生费用；结果与“课件顺序”对比':'同时生成“优先覆盖”和“课件顺序”两组题，便于对比';$('exercise-scope').textContent=n?`将从 ${n} 个知识点生成 ${$('count').value||'?'} 道题 · ${(paperActive()?(toolAgent()?'覆盖驱动智能体':'固定流程组卷'):optionTitle($('question-type')))} · ${$('difficulty').selectedOptions[0]?.text.split(' · ')[1]||''} · ${provider?optionTitle($('model-provider'))+(model?' / '+model:''):'本地规则'}`:'请先在左侧勾选至少一个知识点';}
function updateSteps(){const n=chosen().length,stage=!n?1:!result?2:3;for(const b of document.querySelectorAll('[data-step]')){const s=Number(b.dataset.step),state=s<stage?'done':s===stage||(stage===3&&s===4)?'current':'todo';b.dataset.state=state;b.disabled=s>2&&!result;if(state==='current')b.setAttribute('aria-current','step');else b.removeAttribute('aria-current');}$('step-scope').textContent=n?`已选 ${n} 个知识点`:'尚未勾选';}
for(const b of document.querySelectorAll('[data-step]'))b.addEventListener('click',()=>$(b.dataset.target).scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'}));
for(const b of document.querySelectorAll('[data-delta]'))b.addEventListener('click',()=>{const c=$('count');c.value=String(Math.min(100,Math.max(1,(Number(c.value)||0)+Number(b.dataset.delta))));c.dispatchEvent(new Event('input'));});
function setBusy(value){busy=value;$('controls').disabled=value;$('controls').setAttribute('aria-busy',String(value));}
async function request(url,options={}){const r=await fetch(url,options);if(!r.ok){let d;try{d=await r.json();}catch{}if(d?.code==='auth_required'||d?.code==='password_change_required')expired();throw Error(typeof d?.detail==='string'?d.detail:`操作失败（${r.status}），请重试。`);}return r;}
async function action(work){if(busy)return;setBusy(true);try{await work();}catch(e){notice(e instanceof TypeError?'无法连接本机服务，请检查启动窗口是否仍在运行。':e.message,true);}finally{setBusy(false);}}
function dropProposal(message){if(!cardProposal)return;cardProposal=null;$('model-card-proposals').replaceChildren();if(message)notice(message);}
function renderCourse(data,isDemo){dropProposal();const sessionBefore=course?.session;course=data;editingLibrary=true;syncCoursePages();invalidate();$('workspace').hidden=false;$('welcome').hidden=true;$('filename').textContent=data.file;$('sample-label').textContent=isDemo?'自编演示样例':'已上传课件';$('filemeta').textContent=`${data.pages} 页 · ${data.points.length} 个候选知识点 · 未提取正文页：${data.skipped.join('、')||'无'}`;$('points').replaceChildren();
 const same=sessionBefore===data.session;
 if(!same){libraryDirty=false;selectedIds=new Set(data.points.length<=8?data.points.map(p=>p.id):[]);pointOffset=0;$('point-query').value='';$('source-query').value='';}
 else selectedIds=new Set([...selectedIds].filter(id=>data.points.some(p=>p.id===id)));
 const chapter=$('chapter-filter').value;renderChapters();
 if(same&&Array.from($('chapter-filter').options).some(o=>o.value===chapter))$('chapter-filter').value=chapter;
 populatePages($('point-page'),Array.from({length:data.pages},(_,i)=>i+1),true,same);
 renderPoints();
 renderLibraryTools();invalidate();notice(data.points.length?'课件已就绪。选择知识点后生成练习。':'未提取到可用知识点。请检查文字层；扫描 PDF 可先进行 OCR 后再上传。',!data.points.length);
}
async function load(url,options,isDemo){if(!confirmDiscard())return;await action(async()=>{notice('正在读取课件…');const data=await (await request(url,options)).json();renderCourse(data,isDemo);switchView(isDemo?'studio':'library');await refreshLibrary();if(data.reused)notice('相同文件已入库，已打开保存的整理版本。');});}
document.querySelectorAll('[data-demo]').forEach(b=>b.addEventListener('click',()=>load(`/api/demo/${b.dataset.demo}`,{method:'POST'},true)));
$('upload').addEventListener('click',()=>{const f=$('file').files[0];if(!f){notice('请先选择 PPTX 或 PDF 文件。',true);return;}if(!/\.(pptx|pdf)$/i.test(f.name)){notice('支持 PPTX 和 PDF 文件。',true);return;}if(f.size>20*1024*1024){notice('文件过大，请使用不超过20 MB 的课件。',true);return;}load(`/api/library/import?filename=${encodeURIComponent(f.name)}${$('import-course').value?'&course_id='+encodeURIComponent($('import-course').value):''}`,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:f},false);});
const dropZone=$('file').closest('.drop-zone');
$('file').addEventListener('change',()=>{const f=$('file').files[0];$('file-name').textContent=f?`${f.name} · ${(f.size/1048576).toFixed(1)} MB`:'点击选择或拖入课件文件';dropZone.classList.toggle('has-file',!!f);});
for(const [type,on] of [['dragenter',true],['dragleave',false],['drop',false]])$('file').addEventListener(type,()=>dropZone.classList.toggle('dragging',on));
$('all').onclick=()=>{for(const p of filteredPoints())selectedIds.add(p.id);renderPoints();invalidate();};
$('none').onclick=()=>{selectedIds.clear();renderPoints();invalidate();};
$('count').addEventListener('input',()=>{invalidate();notice('题量已修改，请重新生成。');});
const paperTypes={single:'单选',judge:'判断',cloze:'填空',short_answer:'简答'};
const paperLevels={recall:'记忆',understand:'理解',apply:'应用'};
function paperActive(){return !!$('model-provider').value && $('paper-mode').value!=='direct';}
const toolAgent=()=>$('paper-mode').value==='tool_agent';
function syncPaperControls(){
  $('paper-mode-row').hidden=!$('model-provider').value;
  $('paper-config').hidden=!paperActive();
  $('question-type').closest('.setting-row').hidden=paperActive();
  $('paper-mode-note').textContent='请选择已确认的知识卡，最多 10 题。'+(toolAgent()
    ?'智能体每一步自主选择查看原文、写题、检查覆盖、审题或结束，程序核验后才允许结束；最多 8 步，每步一次模型调用。'
    :'规划、生成、审题各调用一次，有待修订题时再调用一次。');
}
function paperConfig(){
  const inputs=[...$('paper-quotas').querySelectorAll('input')].filter(el=>el.value!=='');
  const quotas=Object.fromEntries(inputs.map(el=>[el.dataset.kind,Number(el.value)]));
  if(inputs.some(el=>!el.validity.valid)||inputs.length&&Object.values(quotas).reduce((a,b)=>a+b,0)!==Number($('count').value))
    throw Error('请填写非负整数配额，各题型总数须等于题量。');
  return {quotas,level:$('paper-level').value};
}
for(const id of ['paper-mode','paper-level','paper-quotas'])$(id).addEventListener('change',()=>{invalidate();describeSettings();});
function selection(){const count=Number($('count').value),ids=chosen();if(!course||!ids.length)throw Error('请选择至少一个知识点。');if(!Number.isInteger(count)||count<1||count>100)throw Error('题量应为1至100的整数。');return {session:course.session,ids,count,question_type:paperActive()?'auto':$('question-type').value,difficulty:$('difficulty').value};}
function options(payload){return {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)};}
function showResult(){renderModelLabels();renderRepair();$('repair').hidden=!!result.agent;const total=result.knowledge.length;for(const [key,id] of [['coverage','planned'],['baseline','baseline']]){const r=result[key];$(id).textContent=`${r.covered.length} / ${total}`;$(id+'-bar').value=total?r.covered.length/total:0;const missing=r.missing.map(x=>result.knowledge.find(p=>p.id===x)?.name||x);$(id+'-missing').textContent=missing.length?`未覆盖：${missing.join('、')}`:'全部考点均已覆盖';$(id+'-missing').className=missing.length?'missing':'missing none';}const lead=result.coverage.covered.length-result.baseline.covered.length;$('planned-flag').hidden=lead<=0;$('baseline-flag').hidden=lead>=0;$('quantity').textContent=`请求 ${result.coverage.requested} 道，实际生成 ${result.coverage.generated} 道。`+(result.coverage.generated<result.coverage.requested?'候选题不足，已按实际数量返回。':'');$('results').hidden=false;$('result-empty').hidden=true;updateSteps();showQuestions();}
const verdictText=value=>value===true?'是':value===false?'否':'未核对';
function questionHeading(q, index) {
  const head = node('div', undefined, 'q-head');
  head.append(node('span', '第 ' + String(index + 1).padStart(2, '0') + ' 题', 'q-number'));
  const topic = node('div', undefined, 'q-topic');
  if (q.point) topic.append(node('span', q.point, 'q-point-id'));
  if (q.concept) topic.append(node('strong', q.concept));
  head.append(topic);
  if (q.source_page != null) head.append(node('span', `课件第 ${q.source_page} 页`, 'q-page'));
  return head;
}

function questionReviewStatus(review = {}) {
  const tests = review?.actually_tests_point, correct = review?.answer_correct;
  let text = '待人工核对';
  if (tests === true && correct === true) text = '已核对 · 考点与答案均通过';
  else if (tests != null || correct != null) {
    text = `考查目标考点：${verdictText(tests)}　答案正确：${verdictText(correct)}`;
  }
  if (review?.reviewer) text += ' · 核对人：' + review.reviewer;
  return node('p', text, 'q-review-status');
}

function questionAudit(step) {
  const trace = node('details', undefined, 'q-audit');
  const action = step.decision.action;
  const labels = {keep:'保留', manual:'需人工核对', revise:'已修订，待人工核对', change_type:'已换题型，待人工核对'};
  trace.append(node('summary', '智能审题 · ' + (step.revised ? '重写后' : '') + labels[action]));
  const notes = node('dl');
  const fields = [['规划', step.plan.reason], ['审题', step.decision.reason]];
  if (step.revised || action === 'revise' || action === 'change_type') {
    fields.push(['修订前', step.before.stem], ['原答案', step.before.answer]);
  }
  for (const [label, value] of fields) notes.append(node('dt', label), node('dd', value));
  trace.append(notes);
  return trace;
}

function showQuestions() {
  document.querySelectorAll('[data-strategy]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.strategy === strategy)));
  const list = $('questions');
  list.setAttribute('aria-labelledby', strategy + '-tab');
  list.replaceChildren();
  renderReviewSummary();
  result[strategy].questions.forEach((q, i) => {
    const el = node('article', undefined, 'question');
    el.append(questionHeading(q, i), node('h3', q.stem));
    const attributes = [paperTypes[q.question_type], paperLevels[q.level],
      q.difficulty === 'guided' && '附答案线索', q.model_call_id && '模型生成'].filter(Boolean);
    if (attributes.length) el.append(node('p', attributes.join('　·　'), 'q-attributes'));
    for (const [n, opt] of (q.options || []).entries()) el.append(node('p', 'ABCD'[n] + '. ' + opt, 'q-option'));
    const answer = node('div', undefined, 'answer');
    answer.append(node('strong', '参考答案'), node('span', q.answer));
    el.append(answer);
    if (q.explanation) {
      const explain = node('div', undefined, 'answer explanation');
      explain.append(node('strong', '解析'), node('span', q.explanation));
      el.append(explain);
    }
    const step = result.agent?.slots?.[i];
    if (step && strategy === 'coverage') el.append(questionAudit(step));
    const tools = node('div', undefined, 'q-tools'), source = node('details', undefined, 'q-source');
    source.append(node('summary', '查看课件原文'), node('p', q.source_text, 'evidence'));
    tools.append(source);
    appendQuestionEditor(tools, q, i);
    el.append(tools, questionReviewStatus(q.review));
    list.append(el);
  });
}
$('generate').addEventListener('click',()=>action(async()=>{const s=selection(),provider=$('model-provider').value,model=$('model-choice').value;if(provider){if($('model-choice').dataset.provider!==provider||!catalogModels.some(m=>m.id===model))throw Error('模型列表尚未与当前服务商对齐，请重新选择服务商后再生成。');}const agent=paperActive(),extra=agent?paperConfig():{};notice(agent?(toolAgent()?'智能体正在逐步查看原文、写题、检查覆盖与审题，最多 8 步，请等待…':'正在逐题规划、生成并审题，请等待…'):provider?'正在调用模型，最长等待90秒；失败不自动重试…':'正在生成两组练习…');const next=await (await request(agent?(toolAgent()?'/api/models/tool-agent':'/api/models/agent'):provider?'/api/models/generate':'/api/compare',options(provider?{...s,...extra,provider,model,effort:$('model-effort').value||'off'}:s))).json();result=next;strategy='coverage';showResult();notice('练习已生成，原文依据可展开查看。');}));
document.querySelectorAll('[data-strategy]').forEach(b=>b.addEventListener('click',()=>{strategy=b.dataset.strategy;if(result)showQuestions();}));
$('export').addEventListener('click',()=>action(async()=>{if(!result)return;const blob=new Blob([JSON.stringify(result,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),link=node('a');link.href=url;link.download=course.file.replace(/\.(pptx|pdf)$/i,'')+'_出题记录.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);notice('已下载当前结果，包含补题前后记录（如已补题）和来源。');}));

function appendEditor(row,p){
 const card=Boolean(course.library)&&'core' in p,box=node('details',undefined,'editor');box.append(node('summary',card?'整理知识卡':'编辑名称与出题依据'));
 const name=node('input');name.value=p.name;name.maxLength=120;name.setAttribute('aria-label','知识点名称');
 const chapter=node('input');chapter.value=p.chapter||'';chapter.maxLength=120;chapter.placeholder='例如 第一章 / 逻辑运算';chapter.setAttribute('aria-label','所属章节');
 const nameLabel=node('label','知识点名称'),chapterLabel=node('label','所属章节');nameLabel.append(name);chapterLabel.append(chapter);box.append(nameLabel,chapterLabel);
 const fields={};if(card)for(const [field,label]of[['core','核心内容'],['conditions','适用条件与例外']]){const wrap=node('label',label),input=node('textarea');input.value=p[field]||'';input.maxLength=8000;input.setAttribute('aria-label',label);wrap.append(input);box.append(wrap);fields[field]=input;}
 box.append(node('p','取消勾选不可靠的原文后，该段不再用于出题；原文仍保留。','small muted'));
 const checks=[];for(const e of p.evidence){const label=node('label',undefined,'evidence-choice'),check=node('input');check.type='checkbox';check.checked=e.enabled!==false;checks.push([check,e.order]);label.append(check,node('span',`第${e.page}页：${e.text}`));box.append(label);}
 let status;if(card){const label=node('label','核对状态');status=node('select');status.setAttribute('aria-label','知识卡状态');for(const [value,text]of[['pending','待核对'],['confirmed','已确认'],['disabled','停用出题']]){const o=node('option',text);o.value=value;status.append(o);}status.value=p.status||'pending';label.append(status);const hint=node('p','修改名称、内容或依据后状态自动改回“待核对”；核对无误后再选“已确认”，一并保存。','small muted');hint.setAttribute('aria-live','polite');box.append(label,hint);
  for(const input of [name,chapter,...Object.values(fields),...checks.map(([c])=>c)])input.addEventListener('input',()=>{if(status.value==='confirmed'){status.value='pending';hint.textContent='内容已修改，状态已改回“待核对”。核对无误后请重新选择“已确认”再保存。';}});}
 const save=node('button',card?'保存知识卡':'保存知识点','primary');save.type='button';save.addEventListener('click',()=>editKnowledge({operation:'update',ids:[p.id],name:name.value,chapter:chapter.value,orders:checks.filter(([c])=>c.checked).map(([,o])=>o),...(card?{core:fields.core.value,conditions:fields.conditions.value,status:status.value}:{})}));box.append(save);row.append(box);
}
async function editKnowledge(edit){await action(async()=>{if(!course)throw Error('请先载入课件。');if(cardProposal)dropProposal('课件已修改，未采纳的模型建议已清空，请重新生成。');const selected=chosen(),isDemo=$('sample-label').textContent==='自编演示样例';const enabled=points=>points.flatMap(p=>p.evidence).filter(e=>e.enabled!==false).length,before=course.points.filter(p=>selected.includes(p.id));const data=await (await request('/api/knowledge',options({session:course.session,...edit}))).json();renderCourse(data,isDemo);markLibrary(true);selectedIds=edit.operation==='merge'?new Set():new Set(selected.filter(id=>data.points.some(p=>p.id===id)));renderPoints();invalidate();
 const after=data.points.filter(p=>selected.includes(p.id)),empty=after.filter(p=>!p.evidence.some(e=>e.enabled!==false)).map(p=>p.name),off=enabled(before)-enabled(after),save=course.library?'请点击“保存整理到课件库”持久保存；':'';
 notice({merge:'已合并，勾选已清空，可继续选择下一组。来源页与原文已保留；可撤销最近20次编辑。',tidy:off?`已停用 ${off} 条碎片或重复依据，涉及的卡改回待核对；原文仍保留，可在卡片中重新勾选或撤销。${empty.length?'以下卡已没有可出题依据：'+empty.slice(0,5).join('、')+(empty.length>5?' 等':'')+'。':''}`:'所选卡片没有可停用的碎片或重复依据。',update:edit.core!==undefined?`知识卡已保存，状态为“${cardStatus[edit.status]}”。${save}可撤销最近20次编辑。`:'知识点已更新，来源页与原文已保留。请重新生成；可撤销最近20次编辑。'}[edit.operation]||'已撤销上次编辑。');});}
$('merge').addEventListener('click',()=>editKnowledge({operation:'merge',ids:chosen()}));
$('tidy-evidence').addEventListener('click',()=>editKnowledge({operation:'tidy',ids:chosen()}));
$('delete-points').addEventListener('click',()=>editKnowledge({operation:'delete',ids:chosen()}));
$('undo').addEventListener('click',()=>editKnowledge({operation:'undo'}));
function renderChapters(){const select=$('chapter-filter');select.replaceChildren();const all=node('option','全部章节');all.value='*';select.append(all);for(const chapter of [...new Set(course.points.map(p=>p.chapter||'未分章'))]){const option=node('option',chapter);option.value=chapter;select.append(option);}}
for(const id of ['chapter-filter','point-page','point-query'])$(id).addEventListener('input',()=>{pointOffset=0;renderPoints();});


for(const id of ['question-type','difficulty'])$(id).addEventListener('change',()=>{invalidate();notice('出题配置已修改，请重新生成。');});
for(const id of ['question-type','difficulty','model-provider'])renderChoices(id);

$('repair').addEventListener('click',()=>action(async()=>{if(!result)return;if(result.edit_history?.length)throw Error('当前结果已编辑，请先导出记录；重新生成后再补题，以免覆盖核对内容。');if(strategy==='repaired')throw Error('已展示本次修补结果，请切回原策略后操作。');if(result.model&&strategy!=='coverage')throw Error('模型结果请切到模型生成标签后补题。');const next=await(await request(result.model?'/api/models/repair':'/api/repair',options(result.model?{...selection(),provider:result.model.provider,call_id:result.model.call_id}:{...selection(),source:strategy}))).json();result=next;strategy='repaired';showResult();notice('补题完成；无法覆盖的知识点及原因已保留。');}));
function renderRepair(){const r=result?.repair;$('repaired-tab').hidden=!r;$('repair-report').hidden=!r;$('repair-report').replaceChildren();if(!r)return;const report=$('repair-report');report.append(node('p',`题量 ${r.before.generated} → ${r.after.generated}；关联覆盖 ${r.before.covered.length} → ${r.after.covered.length} / ${r.before.targets.length}`,'repair-summary'));const list=node('ul');for(const c of r.changes)list.append(node('li',c.action==='replace'?`第${c.index+1}题：${c.removed.concept} → ${c.added.concept}（替换重复覆盖）`:`新增：${c.added.concept}`,'change'));if(!r.changes.length)list.append(node('li','本次没有可执行的补题调整。'));for(const u of r.unresolved)list.append(node('li',`仍未覆盖 ${result.knowledge.find(p=>p.id===u.point)?.name||u.point}：${u.reason}`,'unresolved'));report.append(list,node('p','补题结果在“补题后的题目”标签中查看。','small muted'));}

function renderReviewSummary(){let el=$('review-summary');if(!el){el=node('div',undefined,'review-summary');el.id='review-summary';$('questions').before(el);}const s=reviewSummary(result[strategy]);el.replaceChildren(statBox(s.total,'本策略题目'),statBox(`${s.fullyReviewed} / ${s.total}`,'两项均已核对'),statBox(s.answerReviewed?`${s.answerCorrect} / ${s.answerReviewed}`:'—','答案正确 / 已核对'),statBox(`${s.coverageReviewed} / ${s.total}`,'考查关系已核对'),statBox(`${s.confirmedPoints.length} / ${result[strategy].targets.length}`,'确认考查的知识点'),node('p','未核对不算错误，标签关联不算确认。','small muted'));}
function appendQuestionEditor(el,q,index){
 const box=node('details',undefined,'question-editor'),form=node('div',undefined,'q-form');box.append(node('summary','编辑与核对'),form);
 const inputs={};for(const [field,label,max] of [['stem','题干',8000],['answer','答案',8000],['explanation','解析',12000],['note','核对说明',4000],['reviewer','核对人',120]]){const wrap=node('label',label,field==='reviewer'?undefined:'wide'),input=node(field==='reviewer'?'input':'textarea');input.setAttribute('aria-label',label);input.maxLength=max;input.value=field==='note'||field==='reviewer'?(q.review?.[field]||''):(q[field]||'');wrap.append(input);form.append(wrap);inputs[field]=input;}
 for(const [field,label] of [['actually_tests_point','确实考查该知识点'],['answer_correct','答案正确']]){const wrap=node('label',label),select=node('select');select.setAttribute('aria-label',label);for(const [value,text] of [['','未核对'],['true','是'],['false','否']]){const option=node('option',text);option.value=value;select.append(option);}select.value=q.review?.[field]===true?'true':q.review?.[field]===false?'false':'';wrap.append(select);form.append(wrap);inputs[field]=select;}
 if(q.question_type==='single'){
   const label=node('label','选项（每行一项，按 A–D 排列）','wide'),field=node('textarea');
   field.value=q.options.join('\n');label.append(field);form.append(label);inputs.options=field;
 }
 for(const field of ['stem','answer','explanation',...(inputs.options?['options']:[])])inputs[field].addEventListener('input',()=>{inputs.actually_tests_point.value='';inputs.answer_correct.value='';});
 form.append(node('p','修改题干、答案或解析会清空原核对选择，请按修改后的内容重新判断。核对人由录入者填写，不验证身份。','small muted wide'));
 const save=node('button','保存题目与核对','primary');save.type='button';save.addEventListener('click',()=>action(async()=>{const values=Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value]));for(const field of ['actually_tests_point','answer_correct'])values[field]=values[field]===''?null:values[field]==='true';applyReview(result,strategy,index,values);showResult();notice('题目已保存到当前结果，原文与修改记录已保留。请保存到历史，以便刷新或重启后恢复。');}));const actions=node('div',undefined,'q-form-actions wide');actions.append(save);form.append(actions);
 if(q.original){const original=node('details',undefined,'wide');original.append(node('summary','查看修改前题目'),node('p',q.original.stem),node('p',`原答案：${q.original.answer}`));form.append(original);}
 el.append(box);
}

function snapshotPayload(){if(!result)throw Error('请先生成题目。');const config=selection();if(result.agent)config.question_type='auto';return {config,result,strategy};}
function filterHistory() {
  const query = $('history-query').value.trim().toLocaleLowerCase();
  const rows = $('history-list').querySelectorAll('.history-row');
  let count = 0;
  for (const row of rows) {
    row.hidden = !row.firstElementChild.textContent.toLocaleLowerCase().includes(query);
    if (!row.hidden) count++;
  }
  $('history-matches').textContent = query && rows.length ? (count ? `找到 ${count} 条记录` : '没有匹配记录，试试其他名称或日期。') : '';
}
$('history-query').addEventListener('input', filterHistory);
async function refreshHistory(){const data=await (await request('/api/history')).json();$('history-list').replaceChildren();if(!data.items.length)$('history-list').append(node('p','还没有保存的任务。','muted'));for(const item of data.items){const row=node('div',undefined,'history-row');row.append(node('span',`${item.title} · ${new Date(item.created).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})}`));const button=node('button','恢复');button.type='button';button.addEventListener('click',()=>action(async()=>{const data=await (await request(`/api/history/${item.id}/restore`,{method:'POST'})).json();renderCourse(data.course,false);switchView('studio');$('sample-label').textContent='历史任务';$('count').value=data.config.count;$('question-type').value=data.config.question_type;$('difficulty').value=data.config.difficulty;selectedIds=new Set(data.config.ids);renderPoints();invalidate();$('paper-mode').value='direct';result=data.result;strategy=data.strategy;showResult();notice('已恢复保存时的知识点、配置、题目和核对记录。继续修改后请另存新记录。');}));row.append(button);$('history-list').append(row);}filterHistory();}
$('refresh-history').addEventListener('click',()=>action(refreshHistory));
$('save-history').addEventListener('click',()=>action(async()=>{await (await request('/api/history',options(snapshotPayload()))).json();await refreshHistory();notice('已保存到本地历史。刷新或重启后，点击刷新列表即可恢复。');}));
for(const [id,kind,label] of [['export-practice','practice','练习版'],['export-answers','answers','解析版']])$(id).addEventListener('click',()=>action(async()=>{const response=await request(`/api/export/word/${kind}`,options(snapshotPayload()));const blob=await response.blob(),url=URL.createObjectURL(blob),link=node('a');link.href=url;link.download=course.file.replace(/\.(pptx|pdf)$/i,'')+'_'+label+'.docx';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);notice(`已导出当前策略的${label}Word。`);}));

async function refreshLibrary(){
 const data=await(await request('/api/library?q='+encodeURIComponent($('library-query').value))).json();
 $('library-list').replaceChildren();const old=$('import-course').value;const select=$('import-course');select.replaceChildren();const option=node('option','作为独立课件');option.value='';select.append(option);const seen=new Set();
 for(const item of data.items){
  if(!seen.has(item.course_id)){const o=node('option','作为新版本：'+item.filename);o.value=item.course_id;select.append(o);seen.add(item.course_id);}
  $('library-list').append(libraryCard(item));
 }
 if(seen.has(old))select.value=old;
 const query=$('library-query').value.trim();
 $('library-count').textContent=query?`“${query}”匹配 ${data.items.length} 份课件`:`共 ${data.items.length} 份课件`;
 if(!data.items.length){const empty=node('div',undefined,'library-empty');empty.append(node('strong',query?'没有匹配的课件':'课件库还是空的'),node('span',query?'换个关键词，或清空搜索框后回车。':'在上方导入第一份 PPTX 或 PDF 课件。'));$('library-list').append(empty);}
}
function libraryCard(item){
 const open=async studio=>{if(!confirmDiscard())return;await action(async()=>{renderCourse(await(await request(`/api/library/${item.id}/open`,{method:'POST'})).json(),false);markLibrary(false);if(studio)switchView('studio');});};
 const ext=(item.filename.split('.').pop()||'').toUpperCase(),card=node('article',undefined,'library-card'),head=node('div',undefined,'library-card-head');
 head.append(node('span',ext,'file-type '+ext.toLowerCase()),node('h3',item.filename));
 const date=new Date(item.created).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai'});
 const meta=node('p',[`文件第 ${item.version} 版`,`整理修订 ${item.revision}`,item.pages?`${item.pages} 页`:'',`${date} 入库`].filter(Boolean).join(' · '),'small muted');
 const progress=node('div',undefined,'card-progress'),bar=document.createElement('progress');bar.max=item.points||1;bar.value=item.confirmed||0;bar.setAttribute('aria-label','知识卡确认进度');
 progress.append(node('span',`${item.points} 个知识点 · 已确认 ${item.confirmed||0}`),bar);
 const actions=node('div',undefined,'library-card-actions'),edit=node('button','打开整理','primary'),studio=node('button','直接出题');
 edit.type=studio.type='button';edit.onclick=()=>open(false);studio.onclick=()=>open(true);actions.append(edit,studio);
 card.append(head,meta,progress,actions);return card;
}
function renderLibraryStats(){
 const points=course.points,count=s=>points.filter(p=>(p.status||'pending')===s).length,confirmed=count('confirmed');
 const bar=document.createElement('progress');bar.max=points.length||1;bar.value=confirmed;bar.setAttribute('aria-label','知识卡确认进度');
 const progress=node('div',undefined,'stat-progress');progress.append(node('span',`知识卡确认进度 ${points.length?Math.round(confirmed/points.length*100):0}%`),bar);
 $('library-stats').replaceChildren(statBox(points.length,'知识点'),statBox(confirmed,'已确认','confirmed'),statBox(count('pending'),'待核对','pending'),statBox(count('disabled'),'停用出题','disabled'),statBox(course.pages,'原文页数'),progress);
}
function renderLibraryTools(){
 const ref=course.library;$('library-tools').hidden=!ref;$('reparse-block').hidden=!ref;
 $('library-version').textContent=ref?`文件第 ${ref.version} 版 · 整理修订 ${ref.revision} · 共 ${course.pages} 页`:`共 ${course.pages} 页 · 演示样例未入库，整理结果不会保存`;
 if(ref)$('download-original').href=`/api/library/${ref.version_id}/original`;
 $('library-warnings').replaceChildren(...(course.warnings||[]).map(w=>node('p',w)));
 renderLibraryStats();markLibrary(libraryDirty);
 if(course.blocks)updateReaderPages();
 $('reparse-preview').replaceChildren();
}
$('refresh-library').onclick=()=>action(async()=>{await refreshLibrary();await refreshModels();});
$('library-query').onchange=()=>action(async()=>{await refreshLibrary();await refreshModels();});
$('save-library').onclick=()=>action(async()=>{course=await(await request('/api/library/save',options({session:course.session}))).json();libraryDirty=false;renderLibraryTools();invalidate();await refreshLibrary();notice('整理结果已保存。出题版本已更新，请重新生成；刷新或重启后可从课件库继续维护。');});
$('reparse-library').onclick=()=>action(async()=>{const data=await(await request(`/api/library/${course.library.version_id}/reparse`,{method:'POST'})).json();const box=$('reparse-preview');box.replaceChildren(node('h3','重新解析候选与当前整理对比'),node('p','只展示候选；当前编辑和已保存版本均保持不变。请在知识卡中手动采纳需要的修改。','small muted'));const item=(tag,cls,name,lines)=>{const el=node('div',undefined,'reparse-item '+cls),title=node('p');title.append(node('span',tag,'card-status'),node('strong',name));el.append(title,...lines.map(t=>node('p',t,'small')));box.append(el);};for(const p of data.draft.points){const old=course.points.find(x=>x.name===p.name);item(old?'同名候选':'新增候选',old?'same':'new',p.name,['当前核心：'+(old?.core||'无'),'重新摘录：'+p.core]);}const fresh=new Set(data.draft.points.map(p=>p.name));for(const p of course.points.filter(p=>!fresh.has(p.name)))item('仅当前存在','only',p.name,[]);});

async function refreshModels(updated, resetId) {
  modelSettings = updated || (await (await request('/api/models/settings')).json()).providers;
  renderProviders($('provider-cards'), modelSettings, {action, request, options, notice, refreshModels}, resetId);
  const services = modelSettings.filter(p=>p.configured && p.enabled);
  for (const [id, placeholder] of [['model-provider','本地规则'],['card-provider','请选择模型']]) {
    const select=$(id), previous=select.value;
    select.replaceChildren(new Option(placeholder,''),
      ...services.map(p=>new Option(id==='card-provider'?p.name+' · '+p.model:p.name,p.id)));
    if(services.some(p=>p.id===previous)) select.value=previous;
  }
  $('model-provider').options[0].dataset.note='不调用 API，免费';
  for (const option of [...$('model-provider').options].slice(1)) option.dataset.note='调用 API，可能计费';
  renderChoices('model-provider');
  await loadGenerationModels();
}
let catalogModels = [], catalogSeq = 0;
function updateEfforts(previous='off') {
  const levels=catalogModels.find(m=>m.id===$('model-choice').value)?.efforts || [];
  const select=$('model-effort');
  select.replaceChildren(...levels.map(level=>new Option(({off:'关闭',on:'开启',default:'模型默认',low:'低',medium:'中',high:'高',max:'最高'})[level],level)));
  if(levels.includes(previous)) select.value=previous;
  $('effort-label').hidden=!levels.length;
}
async function loadGenerationModels(){
  const seq=++catalogSeq, provider=$('model-provider').value, select=$('model-choice');
  const previous=select.dataset.provider===provider?select.value:'', effort=$('model-effort').value;
  select.dataset.provider=provider;
  select.replaceChildren();catalogModels=[];updateEfforts();$('model-choice-label').hidden=!provider;
  if(!provider){describeSettings();return;}
  try{
    const data=await(await request('/api/models/catalog/'+encodeURIComponent(provider))).json();
    if(seq!==catalogSeq||$('model-provider').value!==provider)return;
    catalogModels=data.models;
    select.replaceChildren(...catalogModels.map(m=>new Option(m.id,m.id)));
    select.value=catalogModels.some(m=>m.id===previous)?previous:data.default;
    updateEfforts(select.value===previous?effort:'off');
    describeSettings();
    if(data.warning)notice(data.warning);
  }catch(e){
    if(seq!==catalogSeq||$('model-provider').value!==provider)return;
    catalogModels=[];select.replaceChildren();updateEfforts();describeSettings();
    throw e;
  }
}
$('model-provider').onchange=()=>action(async()=>{invalidate();await loadGenerationModels();});
$('model-choice').onchange=()=>{invalidate();updateEfforts();};
$('model-effort').onchange=invalidate;
function renderAgentTrace(){
  const agent=result.agent,show=agent?.mode==='tool_agent';$('agent-trace').hidden=!show;$('agent-steps').replaceChildren();if(!show)return;
  const status={finished:'智能体主动结束，程序核验通过',budget_exhausted:'步数预算用尽，由程序终止',stalled:'连续三步动作无效，由程序终止'}[agent.status];
  const missing=agent.unresolved.map(u=>(result.knowledge.find(p=>p.id===u.point)?.name||u.point)+'：'+u.reason);
  $('agent-status').textContent=`${status} · 共 ${agent.steps.length}/${agent.max_steps} 步`+(agent.summary?` · 总结：${agent.summary}`:'')+(missing.length?` · 未解决：${missing.join('；')}`:'');
  for(const s of agent.steps){const li=node('li');li.append(node('strong',`第 ${s.step} 步`),node('p','决策理由：'+(s.reason||'（未说明）'),'small'));
    if(s.error)li.append(node('p',s.error,'fail'));
    const list=node('ul');for(const a of s.actions)list.append(node('li',`${a.ok?'✓':'✗'} ${a.label}：${a.note}`,a.ok?'ok':'fail'));li.append(list);$('agent-steps').append(li);}
}
function renderModelLabels(){renderAgentTrace();const m=result?.model;$('primary-strategy-label').textContent=result.agent?(result.agent.mode==='tool_agent'?'覆盖智能体':'智能组卷'):m?'模型生成':'优先覆盖';$('coverage-tab').textContent=m?'模型生成的题目':'优先覆盖的题目';$('model-audit').hidden=!m;if(m)$('model-audit').href='/api/models/runs/'+encodeURIComponent(m.call_id);}
function showCardProposals(proposal){
  cardProposal=proposal;const box=$('model-card-proposals');box.replaceChildren();
  const banner=node('div',undefined,'proposal-banner');banner.append(node('strong','模型建议（尚未写入当前编辑）'),node('p',proposal.note,'small'));box.append(banner);
  for(const c of proposal.cards){const d=node('details');d.open=true;d.append(node('summary',c.name+' · '+c.chapter),node('p',c.core),node('p','条件：'+(c.conditions||'原文未明确')),node('p','证据：'+c.source_ids.join('、'),'small muted'));box.append(d);}
  const actions=node('div',undefined,'proposal-actions'),accept=node('button','采纳建议','primary'),reject=node('button','放弃建议');
  accept.type=reject.type='button';
  accept.onclick=()=>action(async()=>{const data=await(await request('/api/models/cards/accept',options({session:course.session,call_id:cardProposal.call_id}))).json();const kept=data.kept_selected||[];renderCourse(data,false);markLibrary(true);notice(`已采纳 ${data.accepted||proposal.cards.length} 张建议卡${kept.length?'；选中但未被建议引用的 '+kept.length+' 张原卡已保留':''}。新卡仍待核对，可撤销；请保存整理到课件库。`);});
  reject.onclick=()=>dropProposal('已放弃本次模型建议，当前知识卡未改动。');
  actions.append(accept,reject);box.append(actions);
}
$('model-cards').onclick=()=>action(async()=>{const provider=$('card-provider').value;if(!provider)throw Error('请在整理服务中选择已配置的模型。');const s=selection();notice('正在生成知识卡建议，尚不会修改当前内容…');showCardProposals(await(await request('/api/models/cards',options({...s,count:3,provider}))).json());notice('模型建议已生成：右侧为建议，左侧为当前编辑内容；采纳前不会写入课件库。');});

const views = {
  home: ['研习工作台', '选择功能开始使用，或点击中央圆球阅读系统指南。'],
  guide: ['系统指南', '课件管理、知识整理与练习生成使用说明。'],
  library: ['课件库管理', '按四步整理课件：导入课件、对照原文、整理知识卡、保存并出题。'],
  studio: ['出题模块', '按四步完成一套练习：选择考点、设置练习、对比补题、核对导出。'],
  history: ['练习历史', '恢复已保存的题目、来源和核对记录。'],
  settings: ['模型设置', '管理服务商、密钥和调用额度。'],
  account: ['账号安全', '管理头像、修改密码、恢复码和登录会话。'],
  admin: ['用户管理', '设置注册上限，管理本机账号。']
};
function loadView(view) {
  if (view === 'history') action(refreshHistory);
  if (view === 'settings') action(refreshModels);
  if (view === 'account') action(loadAccount);
  if (view === 'admin') action(loadAdmin);
}
function syncCoursePages() {
  $('library-editor').hidden = !course || !editingLibrary;for(const el of document.querySelectorAll('#view-library .import-panel,#view-library .library-panel,#view-library .library-flow'))el.hidden=!!course && editingLibrary;
  $('editing-file').textContent = course?.file || '';
  $('home-file').textContent = course ? course.file + ' · ' + course.points.length + ' 个知识点' : '尚未打开课件';
  $('home-next').dataset.view = course ? 'studio' : 'library';
  $('home-next').textContent = course ? '继续出题' : '打开课件库';
}
function switchView(view, push = true) {
  if (!Object.hasOwn(views,view) || (view==='admin' && currentUser()?.role!=='admin')) view='home';
  if (push && location.hash !== '#'+view) history.pushState(null,'','#'+view);
  syncCoursePages();
  if(view==='studio'||view==='library') $(view==='studio'?'studio-points':'library-points').append(document.querySelector('.knowledge'));
  window.scrollTo(0,0);
  for (const name of Object.keys(views)) $('view-' + name).hidden = name !== view;
  for (const button of document.querySelectorAll('.app-nav button')) {
    if (button.dataset.view === view) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  const heading = document.querySelector('.page-heading');
  heading.dataset.view = view;
  heading.querySelector('use').setAttribute('href', '#mark-' + view);
  $('view-title').textContent = views[view][0];
  $('view-description').textContent = views[view][1];
}
for (const button of document.querySelectorAll('[data-view]')) {
  button.addEventListener('click', event => {
    event.preventDefault();
    if (busy) return;
    const view = button.dataset.view;
    switchView(view);
    notice('');
    loadView(view);
  });
}
window.addEventListener('popstate',()=>{switchView(location.hash.slice(1),false);loadView(location.hash.slice(1));});
switchView(location.hash.slice(1),false);


function populatePages(select,pages,all,keep){
 const old=keep?select.value:'';select.replaceChildren();
 if(all)select.add(new Option('全部页码',''));
 for(const page of pages)select.add(new Option('第 '+page+' 页',String(page)));
 if([...select.options].some(o=>o.value===old))select.value=old;
}
function filteredPoints(){
 const q=$('point-query').value.trim().toLowerCase(),page=Number($('point-page').value),chapter=$('chapter-filter').value;
 return course.points.filter(p=>(chapter==='*'||(p.chapter||'未分章')===chapter)&&(!page||p.evidence.some(e=>e.page===page))&&(!q||[p.name,p.core,...p.evidence.map(e=>e.text)].join(' ').toLowerCase().includes(q)));
}
function renderPoints(){
 const matches=filteredPoints();pointOffset=Math.min(pointOffset,Math.max(0,Math.floor((matches.length-1)/6)*6));
 const shown=matches.slice(pointOffset,pointOffset+6);$('points').replaceChildren();
 $('point-total').textContent=matches.length?(pointOffset+1)+'–'+(pointOffset+shown.length)+' / '+matches.length+' 项':'没有匹配的知识点';
 $('point-prev').disabled=!pointOffset;$('point-next').disabled=pointOffset+6>=matches.length;
 for(const p of shown){const row=node('div',undefined,'point'),label=node('label'),check=node('input');check.type='checkbox';check.className='point-select';check.value=p.id;check.checked=selectedIds.has(p.id);check.addEventListener('change',()=>{if(check.checked)selectedIds.add(p.id);else selectedIds.delete(p.id);invalidate();notice('范围已修改，请重新生成。');});const name=node('span',`${p.id} · ${p.name}`,'point-name');if(course.library){const status=p.status||'pending';name.append(node('span',cardStatus[status]||cardStatus.pending,'card-status '+status));}const used=p.evidence.filter(e=>e.enabled!==false),pages=[...new Set(used.map(e=>e.page))];name.append(node('small',pages.length?`来源页 ${pages.join('、')}`:`无可出题依据（原文第 ${[...new Set(p.evidence.map(e=>e.page))].join('、')} 页）`));const excerpt=p.core||(/^第\s*\d+\s*页/.test(p.name)?used[0]?.text:'');if(excerpt&&excerpt!==p.name)name.append(node('span',excerpt,'point-excerpt'));label.append(check,name);row.append(label);const tools=node('div',undefined,'point-tools'),details=node('details');details.append(node('summary','原文依据'));for(const e of p.evidence){const block=node('p',undefined,'evidence');block.append(node('strong',`第${e.page}页 · ${e.title||'无标题'}`),node('span',e.text));details.append(block);}tools.append(details);if(course.blocks&&p.evidence.length){const jump=node('button',`原文第 ${(used[0]||p.evidence[0]).page} 页`,'jump-source');jump.type='button';jump.title='在右侧原文中打开来源页，并突出这张卡的依据';jump.onclick=()=>showSource(p);tools.append(jump);}appendEditor(tools,p);row.append(tools);$('points').append(row);}

}
$('point-prev').onclick=()=>{pointOffset-=6;renderPoints();};
$('point-next').onclick=()=>{pointOffset+=6;renderPoints();};
function updateReaderPages(){
 const q=$('source-query').value.trim().toLowerCase();
 const pages=q?[...new Set(course.blocks.filter(b=>(b.text||'').toLowerCase().includes(q)).map(b=>b.page))]:Array.from({length:course.pages},(_,i)=>i+1);
 populatePages($('source-page'),pages,false,true);drawPage();
}
function drawPage(){
 const select=$('source-page'),page=Number(select.value),q=$('source-query').value.trim().toLowerCase();
 const blocks=course.blocks.filter(b=>b.page===page&&(!q||(b.text||'').toLowerCase().includes(q)));
 $('source-total').textContent=q?'匹配 '+select.length+' 页':'共 '+course.pages+' 页';
 $('source-prev').disabled=select.selectedIndex<=0;$('source-next').disabled=select.selectedIndex+1>=select.length;
 const reader=$('library-blocks');reader.replaceChildren();
 for(const block of blocks)reader.append(node('p',block.text||block.warning||'图形内容，请查阅原件。',readerFocus.has(block.id)?'source-focus':undefined));
 if(!blocks.length)reader.append(node('p',q?'没有找到该关键词，请换一个词。':'本页未提取到文字。'));
 reader.scrollTop=0;reader.querySelector('.source-focus')?.scrollIntoView({block:'nearest'});
 const count=course.points.filter(p=>p.evidence.some(e=>e.page===page)).length;
 $('use-page').disabled=!count;$('use-page').textContent=count?'用本页 '+count+' 个知识点出题':'本页没有关联知识点';
}
function showSource(p){
 const used=p.evidence.filter(e=>e.enabled!==false),page=(used[0]||p.evidence[0]).page;
 readerFocus=new Set((used.length?used:p.evidence).map(e=>e.block_id));$('source-query').value='';updateReaderPages();
 $('source-page').value=String(page);drawPage();$('library-blocks').closest('.reader').scrollIntoView({block:'nearest',behavior:'smooth'});
}
$('source-query').oninput=updateReaderPages;$('source-page').onchange=drawPage;
for(const [id,step] of [['source-prev',-1],['source-next',1]])$(id).onclick=()=>{$('source-page').selectedIndex+=step;drawPage();};
$('use-page').onclick=()=>{$('point-page').value=$('source-page').value;$('point-query').value='';$('chapter-filter').value='*';pointOffset=0;selectedIds=new Set(filteredPoints().map(p=>p.id));renderPoints();invalidate();switchView('studio');};
$('back-library').onclick=()=>{editingLibrary=false;syncCoursePages();window.scrollTo(0,0);};

setupAccounts({action,request,options,notice,onSignedIn(){
  switchView(location.hash.slice(1),false);
  const view=document.querySelector('.page-heading').dataset.view;
  action(async()=>{
    await refreshLibrary();await refreshModels();
    if(view==='history')await refreshHistory();
    if(view==='account')await loadAccount();
    if(view==='admin')await loadAdmin();
  });
}});
boot();

