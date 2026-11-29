"""Reproduce the frozen baseline on the public, independently inspected sample."""
import json
from pathlib import Path
from project_paths import PROJECT_ROOT
from backend.coursework.engine import extract, generate

BASE = PROJECT_ROOT / '真实课件'


def main():
    ref = json.loads((BASE/'小样本参照.json').read_text(encoding='utf-8'))
    raw = extract(BASE/ref['file'])
    sample = dict(pages=raw['pages'], skipped=raw['skipped'], points=[])
    for p in raw['points']:
        es = [e for e in p['evidence'] if e['page'] in ref['pages']]
        if es:
            sample['points'].append({**p, 'evidence': es})
    ids = [p['id'] for p in sample['points']]
    result = dict(date='2026-11-22', file=ref['file'], pages=ref['pages'],
                  annotation=ref['annotator'], sample=sample,
                  coverage=generate(sample, ids, 5), baseline=generate(sample, ids, 5, 'order'))
    result['quantity_comparisons'] = [dict(count=n, coverage=generate(sample, ids, n),
                                          baseline=generate(sample, ids, n, 'order')) for n in (5, len(ids))]
    # These judgments were made by reviewing rendered source pages and raw results.
    result['fact_review'] = [
        dict(id='F1', present=True, evidence='K6 / page2', issue='名称含编号'),
        dict(id='F2', present=True, evidence='K8 / page3', issue='与K6未合并'),
        dict(id='F3', present=False, evidence=None, issue='图形真值表未结构化'),
        dict(id='F4', present=True, evidence='K9 / page4', issue='落入泛化页级要点'),
        dict(id='F5', present=True, evidence='K12 / page6', issue='落入泛化页级要点'),
        dict(id='F6', present=False, evidence='K13 / page7', issue='取反横线丢失，L = A语义错误，不可用于出题'),
        dict(id='F7', present=False, evidence=None, issue='图形真值表未结构化')]
    result['conclusion'] = {
        'facts_preserved': '4/7（辅助原页审阅判断，待学生复核；不是正式准确率）',
        'reference_concepts': 3, 'rule_candidate_groups': len(ids),
        'issues': ['普通文本框标题未识别', '同义和带编号名称没有合并',
                   '图表标签混入出题素材', '图形公式取反符号缺失'],
        'coverage_warning': 'covered仅表示规则题目关联到候选ID，不等于正确考查参照知识点；不能将此比例当作教学效果。',
        'next': '编辑候选名称并合并；停用图表标签和损坏公式；保留页码、原文；由学生复核题干答案。'}
    (BASE/'小样本测试结果.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({**result['conclusion'], 'coverage': len(result['coverage']['covered']),
                      'order': len(result['baseline']['covered'])}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
