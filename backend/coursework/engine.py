"""Local, explainable baseline for text-based courseware. No remote calls."""
from itertools import zip_longest
import re
import unicodedata
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


def clean(s):
    return " ".join(s.split())


def key(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).casefold().rstrip("。；;.")


def lines(shape):
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for child in shape.shapes:
            yield from lines(child)
    elif shape.has_table:
        for row in shape.table.rows:
            parts = [clean(c.text) for c in row.cells if clean(c.text)]
            if len(parts) >= 2:
                yield parts[0] + "：" + "；".join(parts[1:])
    elif shape.has_text_frame:
        for para in shape.text_frame.paragraphs:
            if clean(para.text):
                yield clean(para.text)


def extract(path):
    prs = Presentation(path)
    points, skipped, seq = {}, [], 0
    for page, slide in enumerate(prs.slides, 1):
        title_shape = slide.shapes.title
        title = clean(title_shape.text) if title_shape is not None else ""
        usable = False
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            if shape.is_placeholder and str(shape.placeholder_format.type).split()[0] in {"DATE","FOOTER","SLIDE_NUMBER","HEADER"}:
                continue
            for line in lines(shape):
                pair = re.match(r"^([^：:]{1,24})[：:]\s*(.+)$", line)
                if not pair:
                    pair = re.match(r"^([\u4e00-\u9fffA-Za-z0-9]{2,16}?)(?:是指|指的是|定义为)(.{4,})$", line)
                if pair:
                    concept, fact = map(clean, pair.groups())
                else:
                    # Unstructured prose stays attached to the page topic.
                    concept, fact = title or f"第{page}页要点", line
                if len(fact) < 4 or fact.isdecimal():
                    continue
                usable = True
                point = points.setdefault(key(concept), {"id": f"K{len(points)+1}", "name": concept, "evidence": []})
                seq += 1
                point["evidence"].append(dict(page=page, title=title, text=line, fact=fact, defined=bool(pair), order=seq))
        if not usable:
            skipped.append(page)
    return dict(pages=len(prs.slides), skipped=skipped, points=list(points.values()))


def blank_cut(raw, pivot=True):
    """Cloze cut point that falls between words; unsegmented Chinese prefers the position after 是/为."""
    if pivot:
        mark = re.search(r"[，,、：:]", raw)
        if mark and 0 < mark.end() < len(raw)-1:
            return mark.end()
    mid = max(1, len(raw)//2)
    for pattern in (r"\s+", r"是(?![否非])|为(?![了何什])"):
        cuts = [m.end() for m in re.finditer(pattern, raw) if 0 < m.start() and m.end() < len(raw)]
        if cuts:
            return min(cuts, key=lambda i: abs(i-mid))
    return mid


def question(point, e, question_type='auto', difficulty='standard'):
    name, fact = point["name"], e["fact"]
    if e["defined"] and key(name) not in key(fact):
        stem, answer = f"根据以下课件描述，写出对应的知识点：{fact}", name
    elif e["defined"]:
        stem, answer = f"根据第{e['page']}页课件，简述「{name}」的要点。", fact
    else:
        # Use the sentence prefix as context; never silently invent an answer.
        raw = fact.rstrip("。；;.")
        cut = blank_cut(raw)
        stem, answer = f"补全第{e['page']}页课件的原句：{raw[:cut]}____。", raw[cut:].strip()
    if question_type == 'short_answer':
        stem, answer = f"依据第{e['page']}页课件，写出「{name}」的一项要点。", fact
    elif question_type == 'cloze':
        raw = fact.rstrip('。；;.')
        cut = blank_cut(raw, pivot=False)
        stem, answer = f"补全第{e['page']}页课件的原句：{raw[:cut]}____。", raw[cut:].strip()
    if difficulty == 'guided':
        stem += f"（提示：答案共{len(answer)}个字符，以「{answer[:1]}」开头。）"
    q = dict(point=point["id"], concept=name, stem=stem, answer=answer,
                source_page=e["page"], source_text=e["text"], order=e["order"],
                review=dict(actually_tests_point=None,answer_correct=None,note=""))
    if question_type != 'auto' or difficulty != 'standard':
        q.update(question_type=question_type, difficulty=difficulty)
    return q


def generate(data, ids, count, method="coverage", question_type='auto', difficulty='standard'):
    if (count < 1 or not ids or method not in ("coverage","order")
            or question_type not in ('auto', 'short_answer', 'cloze') or difficulty not in ('standard', 'guided')):
        raise ValueError("请选择知识点、有效策略和正整数题量。")
    selected = [p for p in data["points"] if p["id"] in ids]
    if not selected: raise ValueError("未找到选中的知识点。")
    groups = []
    for p in selected:
        seen, qs = set(), []
        for e in p["evidence"]:
            if p.get('status') == 'disabled' or not e.get('enabled', True):
                continue
            q = question(p,e,question_type,difficulty)
            k = key(q["stem"])
            if k not in seen:
                seen.add(k); qs.append(q)
        groups.append(qs)
    pool = (sorted((q for g in groups for q in g),key=lambda q:q["order"]) if method=="order"
            else [q for group in zip_longest(*groups) for q in group if q is not None])
    questions = pool[:count]
    hit = {q["point"] for q in questions}
    return dict(strategy=method,requested=count,generated=len(questions),targets=[p["id"] for p in selected],
                covered=[p["id"] for p in selected if p["id"] in hit],
                missing=[p["id"] for p in selected if p["id"] not in hit],
                questions=questions)
