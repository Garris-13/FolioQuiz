"""Practice and answer documents from a validated, current question batch."""
import io
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from backend.models.paper_agent import TYPES, LEVELS


def render_word(result, strategy, answers=False):
    doc = Document()
    for style in doc.styles:
        for border in list(style.element.iter(qn('w:pBdr'))):
            border.getparent().remove(border)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    sec.top_margin = sec.bottom_margin = Inches(.75)
    sec.left_margin = sec.right_margin = Inches(.85)
    for name, size in [('Normal',11),('Title',22),('Heading 1',14),('Heading 2',12)]:
        style = doc.styles[name]
        style.font.name = 'Microsoft YaHei'
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0,0,0)
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    normal = doc.styles['Normal'].paragraph_format
    normal.line_spacing = 1.3
    normal.space_after = Pt(8)
    doc.core_properties.title = '课件练习解析版' if answers else '课件练习作答版'
    doc.core_properties.author = '课件研习系统'
    doc.add_paragraph(doc.core_properties.title, 'Title')
    names = dict(coverage='优先覆盖',baseline='课件顺序',repaired='补题后')
    if result.get('model'):
        names.update(coverage='模型生成',repaired='模型补题后')
    if result.get('agent'):
        names['coverage']='覆盖智能体' if result['agent'].get('mode')=='tool_agent' else '智能组卷'
    doc.add_paragraph(f"课件：{result['file']}\n策略：{names[strategy]}　题数：{len(result[strategy]['questions'])}")
    if answers:
        doc.add_paragraph('本版提供当前参考答案、课件依据和核对记录。生成题目与用户修改内容均需复核；原文依据不等于已经验证的教学解析。')
    else:
        doc.add_paragraph('请根据所学内容完成练习。本版不附参考答案、解析和原文依据。')
        doc.add_paragraph('姓名：________________　日期：________________')
    for i,q in enumerate(result[strategy]['questions'],1):
        start = len(doc.paragraphs)
        title=f'第{i}题'
        if q.get('level') in LEVELS and q.get('question_type') in TYPES:
            title+=f"　{TYPES[q['question_type']]} · {LEVELS[q['level']]}"
        doc.add_paragraph(title, 'Heading 1')
        doc.add_paragraph(q['stem'])
        for letter, option in zip('ABCD', q.get('options', [])):
            doc.add_paragraph(f'{letter}. {option}')
        if answers:
            doc.add_paragraph('参考答案', 'Heading 2')
            doc.add_paragraph(q['answer'])
            doc.add_paragraph('依据与解析', 'Heading 2')
            doc.add_paragraph(f"关联知识点：{q['concept']}　来源：第{q['source_page']}页")
            doc.add_paragraph(q['source_text'])
            doc.add_paragraph(q.get('explanation') or '尚未补充解析；请结合上述课件依据核对答案。')
            if strategy=='coverage' and result.get('agent'):
                slot=result['agent']['slots'][i-1];verdict=slot['decision']
                label={'keep':'保留','manual':'交人工核对','revise':'已修订，待核对','change_type':'已换题型，待核对'}[verdict['action']]
                if slot.get('revised'):label='重写后'+label
                doc.add_paragraph(f"生成时智能审题：{label}。{verdict['reason']}")
            review=q.get('review',{})
            status=lambda x:'是' if x is True else '否' if x is False else '未核对'
            doc.add_paragraph(f"确实考查知识点：{status(review.get('actually_tests_point'))}；答案正确：{status(review.get('answer_correct'))}。")
            if review.get('reviewer'): doc.add_paragraph('核对人（录入值）：'+review['reviewer'])
            if review.get('note'): doc.add_paragraph('核对说明：'+review['note'])
        else:
            p=doc.add_paragraph('作答：')
            p.paragraph_format.space_after=Pt(46)
        block = doc.paragraphs[start:]
        # Keep ordinary short questions together; allow unusually long edits to flow.
        if sum(len(p.text) for p in block) < 1200:
            for p in block[:-1]:
                p.paragraph_format.keep_with_next = True
    footer=sec.footer.paragraphs[0]
    footer.alignment=2
    footer.add_run('第 ')
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    footer.add_run(' 页')
    buf=io.BytesIO();doc.save(buf);return buf.getvalue()
