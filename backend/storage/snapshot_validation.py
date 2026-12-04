"""Validate editable browser state against server-generated source evidence."""
from copy import deepcopy


def validate_result(canonical, submitted):
    if not isinstance(submitted, dict):
        raise ValueError('缺少当前出题结果。')
    expected = deepcopy(canonical)
    history = submitted.get('edit_history', [])
    if not isinstance(history, list) or len(history) > 2000:
        raise ValueError('修改记录过多，请先导出JSON归档。')
    for entry in history:
        if not isinstance(entry, dict):
            raise ValueError('修改记录格式无效。')
        strategy, index = entry.get('strategy'), entry.get('index')
        if strategy not in ('coverage','baseline','repaired') or strategy not in expected or type(index) is not int:
            raise ValueError('修改记录策略或题号无效。')
        if not 0 <= index < len(expected[strategy]['questions']):
            raise ValueError('修改记录题号超出范围。')
        q = expected[strategy]['questions'][index]
        if entry.get('before') != q:
            raise ValueError('修改记录不连续，请重新载入已保存的版本。')
        after = entry.get('after')
        if not isinstance(after, dict):
            raise ValueError('修改后的题目无效。')
        allowed = {'stem','answer','explanation','review','original'}
        if q.get('question_type')=='single':
            allowed.add('options')
            opts=after.get('options')
            if (not isinstance(opts,list) or len(opts)!=4 or
                any(not isinstance(v,str) or not v.strip() or len(v)>4000 for v in opts) or
                len({v.strip() for v in opts})!=4 or after.get('answer') not in ('A','B','C','D')):
                raise ValueError('单选题选项或答案无效。')
        if q.get('question_type')=='judge' and after.get('answer') not in ('正确','错误'):
            raise ValueError('判断题答案无效。')
        if q.get('level') and q.get('question_type')=='cloze' and '___' not in str(after.get('stem','')):
            raise ValueError('填空题缺少空位。')
        if {k:v for k,v in q.items() if k not in allowed} != {k:v for k,v in after.items() if k not in allowed}:
            raise ValueError('题目来源或知识点关联已被改变。')
        original = q.get('original', dict(stem=q['stem'],answer=q['answer'],explanation=q.get('explanation',''),review=deepcopy(q['review'])))
        if q.get('question_type')=='single' and 'original' not in q:
            original['options']=deepcopy(q['options'])
        if after.get('original') != original:
            raise ValueError('初始题目记录已被改变。')
        for field, limit, required in [('stem',8000,True),('answer',8000,True),('explanation',12000,False)]:
            text = after.get(field, '')
            if not isinstance(text,str) or len(text)>limit or (required and not text.strip()):
                raise ValueError('题目文本为空或过长。')
        review = after.get('review')
        if not isinstance(review,dict):
            raise ValueError('核对记录无效。')
        for field in ['actually_tests_point','answer_correct']:
            if review.get(field) is not None and type(review[field]) is not bool:
                raise ValueError('核对结论必须为是、否或未核对。')
        for field, limit in [('note',4000),('reviewer',120),('recorded_at',64)]:
            if not isinstance(review.get(field,''),str) or len(review.get(field,''))>limit:
                raise ValueError('核对说明格式错误。')
        if any(review.get(k) is not None for k in ['actually_tests_point','answer_correct']) and not review.get('reviewer','').strip():
            raise ValueError('核对结论缺少核对人。')
        if entry.get('recorded_at') != review.get('recorded_at'):
            raise ValueError('核对记录时间不一致。')
        expected[strategy]['questions'][index] = deepcopy(after)
    if history:
        expected['edit_history'] = deepcopy(history)
    if expected != submitted:
        raise ValueError('当前结果与来源或修改记录不匹配，请重新载入。')
    return expected
