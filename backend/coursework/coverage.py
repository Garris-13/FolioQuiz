"""Repair rule coverage without increasing the requested question count."""
from collections import Counter
from copy import deepcopy
from backend.coursework.engine import generate, key


def repair(data, before, question_type='auto', difficulty='standard'):
    after = deepcopy(before)
    questions = after['questions']
    changes, unresolved = [], []
    for point in before['missing']:
        candidates = generate(data, [point], 100, question_type=question_type, difficulty=difficulty)['questions']
        used = {key(q['stem']) for q in questions}
        candidate = next((q for q in candidates if key(q['stem']) not in used), None)
        if candidate is None:
            unresolved.append(dict(point=point, reason='没有可用且不重复的规则候选题，请核对知识点出题依据。'))
            continue
        if len(questions) < before['requested']:
            questions.append(candidate)
            changes.append(dict(action='append', index=len(questions)-1, removed=None, added=deepcopy(candidate)))
            continue
        counts = Counter(q['point'] for q in questions)
        # Replace only redundant coverage; never remove a point's only question.
        index = next((i for i in range(len(questions)-1, -1, -1) if counts[questions[i]['point']] > 1), None)
        if index is None:
            unresolved.append(dict(point=point, reason='固定题量下没有可替换的重复覆盖题；增加题量后重新生成。'))
            continue
        removed = questions[index]
        questions[index] = candidate
        changes.append(dict(action='replace', index=index, removed=deepcopy(removed), added=deepcopy(candidate)))
    hit = {q['point'] for q in questions}
    after.update(strategy='repaired', generated=len(questions),
                 covered=[p for p in before['targets'] if p in hit],
                 missing=[p for p in before['targets'] if p not in hit])
    return dict(before=deepcopy(before), after=after, changes=changes, unresolved=unresolved,
                policy='保持请求题量上限；优先填空位，否则替换重复覆盖题；不伪造缺失知识点的素材。')
