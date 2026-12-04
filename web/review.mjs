// Pure review operations shared by the browser and executable regression checks.
export function reviewSummary(batch) {
  const qs=batch.questions, answers=qs.filter(q=>typeof q.review?.answer_correct==='boolean');
  const coverage=qs.filter(q=>typeof q.review?.actually_tests_point==='boolean');
  return {total:qs.length, answerReviewed:answers.length,
    answerCorrect:answers.filter(q=>q.review.answer_correct).length,
    coverageReviewed:coverage.length,
    confirmedPoints:[...new Set(coverage.filter(q=>q.review.actually_tests_point).map(q=>q.point))],
    fullyReviewed:qs.filter(q=>typeof q.review?.answer_correct==='boolean'&&typeof q.review?.actually_tests_point==='boolean').length};
}

export function applyReview(result,strategy,index,fields,now=new Date().toISOString()) {
  const q=result[strategy]?.questions[index];
  if(!q)throw Error('未找到待编辑的题目。');
  const {stem,answer,explanation='',note='',reviewer='',actually_tests_point=null,answer_correct=null}=fields;
  for(const [label,value,max] of [['题干',stem,8000],['答案',answer,8000],['解析',explanation,12000],['说明',note,4000],['核对人',reviewer,120]]){
    if(typeof value!=='string'||value.length>max||(['题干','答案'].includes(label)&&!value.trim()))throw Error(`${label}为空或超过长度限制。`);
  }
  if(![true,false,null].includes(actually_tests_point)||![true,false,null].includes(answer_correct))throw Error('核对状态无效。');
  if((actually_tests_point!==null||answer_correct!==null)&&!reviewer.trim())throw Error('记录核对结论前，请填写核对人。');
  const opts=fields.options===undefined?q.options:fields.options.split('\n').map(x=>x.trim());
  if(q.question_type==='single'&&(!opts||opts.length!==4||opts.some(v=>!v||v.length>4000)||new Set(opts).size!==4||!['A','B','C','D'].includes(answer.trim())))throw Error('单选题需四个不同选项，答案填 A、B、C 或 D。');
  if(q.question_type==='judge'&&!['正确','错误'].includes(answer.trim()))throw Error('判断题答案应填写正确或错误。');
  if(q.level&&q.question_type==='cloze'&&!stem.includes('___'))throw Error('填空题请保留 ___ 空位。');
  const before=structuredClone(q);
  q.original??={...(q.question_type==='single'?{options:[...q.options]}:{}),stem:q.stem,answer:q.answer,explanation:q.explanation||'',review:structuredClone(q.review)};
  if(q.question_type==='single')q.options=opts;
  Object.assign(q,{stem:stem.trim(),answer:answer.trim(),explanation:explanation.trim(),review:{actually_tests_point,answer_correct,note:note.trim(),reviewer:reviewer.trim(),recorded_at:now}});
  result.edit_history??=[];
  result.edit_history.push({strategy,index,recorded_at:now,before,after:structuredClone(q)});
  // Repair snapshots remain frozen; the editable repaired batch is a separate value.
  return q;
}
