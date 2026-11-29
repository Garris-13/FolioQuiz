"""Deterministic rule experiments; no model or human-quality claims."""
import argparse
import hashlib
import json
from pathlib import Path
from project_paths import PROJECT_ROOT
from backend.coursework.engine import extract, generate, key
from backend.coursework.coverage import repair

BASE=PROJECT_ROOT


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    cases=[];rows=[];sources=[];review={}
    datasets=[('D01','自编电路',BASE/'样例/电路基础.pptx',None),
              ('D02','自编数字电路',BASE/'样例/数字电路.pptx',None),
              ('D03','公开真实课件小样本',BASE/'真实课件/基本逻辑运算.pptx',[2,3,4,6,7])]
    for code,label,path,pages in datasets:
        data=extract(path)
        if pages:
            data['points']=[{**p,'evidence':[e for e in p['evidence'] if e['page'] in pages]} for p in data['points']]
            data['points']=[p for p in data['points'] if p['evidence']]
        ids=[p['id'] for p in data['points']]
        sources.append(dict(id=code,label=label,file=path.name,sha256=sha(path),pages=pages or list(range(1,data['pages']+1)),targets=len(ids),
                            source='本项目自编' if pages is None else '来源详见真实课件/来源记录.json；非本校课件',
                            candidate_groups=data['points']))
        evidence={(p['id'],e['page'],e['text']) for p in data['points'] for e in p['evidence'] if e.get('enabled',True)}
        pool=generate(data,ids,10000)['questions']
        for count in sorted({1,max(1,len(ids)-1),len(ids),len(ids)+2}):
            case_id=f'{code}-N{count}'
            baseline=generate(data,ids,count,'order')
            covered=generate(data,ids,count)
            fixed=repair(data,baseline)
            case=dict(id=case_id,dataset=code,file=path.name,config=dict(ids=ids,count=count,question_type='auto',difficulty='standard'),
                      knowledge=data['points'],baseline=baseline,coverage=covered,repair=fixed,repaired=fixed['after'])
            # Structural invariants, not semantic-quality judgments.
            assert fixed['after']['generated']==baseline['generated']
            assert set(fixed['after']['covered'])>=set(baseline['covered'])
            assert len(covered['covered'])==min(count,len(ids))
            for method in ('baseline','coverage','repaired'):
                batch=case[method];qs=batch['questions']
                valid=sum((q['point'],q['source_page'],q['source_text']) in evidence for q in qs)
                assert valid==len(qs)
                assert len(qs)<=count
                rows.append(dict(case=case_id,dataset=code,label=label,method=method,requested=count,generated=len(qs),
                                 targets=len(ids),covered=len(batch['covered']),association_coverage=len(batch['covered'])/len(ids),
                                 missing='、'.join(batch['missing']),pool=len(pool),shortage=count-len(qs),
                                 duplicate_stems=len(qs)-len({key(q['stem']) for q in qs}),source_matches=valid,
                                 replacements=len(fixed['changes']) if method=='repaired' else 0))
                if count==len(ids):
                    for q in qs:
                        signature=json.dumps([code,q['point'],q['source_page'],q['stem'],q['answer']],ensure_ascii=False)
                        token=hashlib.sha256(signature.encode()).hexdigest()[:12]
                        entry=review.setdefault(token,dict(id='Q-'+token,dataset=code,file=path.name,point=q['point'],concept=q['concept'],
                                                          page=q['source_page'],stem=q['stem'],answer=q['answer'],source=q['source_text'],methods=[]))
                        entry['methods'].append(method)
            cases.append(case)
    return dict(protocol=dict(version=2,date='2026-11-29',scope='固定题量的规则选题与补题机制实验；未接模型，未作人工质量评价',
                              revision='第2版：原句填空改为在词边界或“是/为”之后挖空，选题与补题逻辑不变；第1版结果见规则实验原始记录.json',
                              main_comparison='每个数据集固定相同的候选知识点、原文候选池、题型、提示量和题量；对照顺序、优先覆盖、顺序后补题',
                              metrics='关联覆盖=至少关联一题的候选ID数/候选ID总数；重复为规范化题干完全相同；来源匹配不代表语义正确',
                              limitations='仅2份自编样例和1份公开课件的5页；原始规则可能把图表标签当考点；不是正式模型A/B/C实验',
                              human_review='仅准备等于目标数题量时的去重题目，核对项留空；不能计算人工正确率或真实考查覆盖',
                              code_sha256={name:sha(BASE/name) for name in ['backend/coursework/engine.py','backend/coursework/coverage.py','scripts/run_experiments.py']}),
                sources=sources,cases=cases,summary=rows,review=list(review.values()))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=BASE/'实验/规则实验原始记录.json');args=parser.parse_args()
    result=run();args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(cases=len(result['cases']),rows=len(result['summary']),review_questions=len(result['review']),
                         main=[r for r in result['summary'] if r['requested']==r['targets']]),ensure_ascii=False,indent=2))
