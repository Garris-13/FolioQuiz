"""Explicit user edits. Original evidence text and page numbers remain immutable."""
import re
from copy import deepcopy
from backend.coursework.engine import key


def fragment(text):
    """Labels, table cells, broken list items and truncated formulas; a heuristic the user reviews afterwards."""
    body = re.sub(r'^[\s●•○▪◆■*\-\d.()（）]+', '', text).strip()
    cjk = len(re.findall(r'[\u4e00-\u9fff]', body))
    words = len(re.findall(r'[A-Za-z]+', body))
    if cjk >= 6 or words >= 4 or ('=' in body and len(body) >= 8):
        return False
    return not (re.search(r'[。！？.!?]$', body) and (cjk >= 4 or words >= 3))


def tidy(points):
    seen = set()
    for p, e in sorted(((p, e) for p in points for e in p['evidence'] if e.get('enabled', True)), key=lambda x: x[1]['order']):
        same = re.sub(r'[\s●•○▪◆■]+', '', e['text']).casefold()
        if fragment(e['text']) or same in seen:
            e['enabled'] = False
            if 'status' in p:
                p['status'] = 'pending'
        seen.add(same)


def edit_knowledge(data, operation, ids, name='', chapter='', orders=None, card=None):
    result = deepcopy(data)
    points = result['points']
    selected = [p for p in points if p['id'] in ids]
    if not ids or len(ids) != len(set(ids)) or len(selected) != len(ids):
        raise ValueError('知识点选择无效。')
    if operation == 'merge':
        if len(selected) < 2:
            raise ValueError('合并至少需要选择两个知识点。')
        target = selected[0]
        if 'core' in target:
            joined = lambda field: '\n'.join(dict.fromkeys(t for p in selected if (t := p.get(field, '').strip())))[:8000]
            target['core'], target['conditions'] = joined('core'), joined('conditions')
            target['status'] = 'pending'
        target['evidence'] = sorted([e for p in selected for e in p['evidence']], key=lambda e:e['order'])
        target['merged_from'] = list(dict.fromkeys(x for p in selected for x in [p['id'], *p.get('merged_from', [])]))
        result['points'] = [p for p in points if p not in selected[1:]]
    elif operation == 'delete':
        result['points'] = [p for p in points if p['id'] not in ids]
    elif operation == 'tidy':
        tidy(selected)
    elif operation == 'update':
        if len(selected) != 1 or not name.strip():
            raise ValueError('请填写知识点名称，每次编辑一个知识点。')
        p = selected[0]
        if any(other['id'] != p['id'] and key(other['name']) == key(name) for other in points):
            raise ValueError('已有同名知识点，请使用合并操作。')
        if orders is None or not set(orders) <= {e['order'] for e in p['evidence']}:
            raise ValueError('原文选择无效。')
        p['name'], p['chapter'] = name.strip(), chapter.strip()
        if card is not None and 'core' in p:
            if not card['core'].strip():
                raise ValueError('核心内容不能为空。')
            p.update(core=card['core'].strip(), conditions=card['conditions'].strip(), status=card['status'])
        elif 'status' in p:
            p['status'] = 'pending'
        for e in p['evidence']:
            e['enabled'] = e['order'] in orders
    else:
        raise ValueError('不支持的编辑操作。')
    return result
