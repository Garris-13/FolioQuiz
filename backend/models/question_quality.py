"""Check the traceability of a model's review before accepting its decision."""
import re
import unicodedata
from pydantic import BaseModel, Field

GUIDANCE = (
    '理解题须要求比较、解释或辨析，应用题须把规则用于新条件。照读原句能答对只算记忆。'
    '审题时额外提供student_step：学生必须执行的具体操作。'
    '逐个核查解析中的事实和推导，不得引入未给出的规律。优先直接引用证据。'
    'keep时，对解析中非原文直引的每个分句（按。！？；，分隔），在supports数组中记录'
    '{"claim":"该分句原文","quote":"该题指定证据中的逐字片段","inference":"说明该片段与题设如何推出分句"}。'
    '无法推出即要求重写，或交人工。通用课程常识不能代替证据。'
)


class Support(BaseModel):
    claim: str = Field(max_length=4000)
    quote: str = Field(max_length=4000)
    inference: str = Field(max_length=1500)


class QualityReview(BaseModel):
    student_step: str = Field(default='', max_length=800)
    supports: list[Support] = Field(default_factory=list, max_length=40)


def normalized(text):
    text = unicodedata.normalize('NFKC',text).casefold()
    return re.sub(r"""[\s。!?;,:“”‘’"'、]+""", '', text)


def review_issue(q, audit):
    source = normalized(q['source_text'])
    if q['level'] in ('understand', 'apply'):
        stem = normalized(q['stem'])
        if q['question_type']=='judge':
            core = re.sub(r'^(?:判断正误|判断题|判断下列说法是否正确|在.{1,12}?电路中)', '', stem)
            core = re.sub(r'(?:判断正误|是否正确|对吗)$', '', core)
            if len(core)>=5 and core in source:
                return '判断题的陈述可在原文直接找到，当前层次需要学生解释、比较或使用新条件。'
        if not audit.get('student_step','').strip():
            return '缺少学生完成该题必须执行的推理步骤。'
    explanation = normalized(q['explanation'])
    supported = [normalized(s['claim']) for s in audit.get('supports',[])
                 if normalized(s['claim']) in explanation and normalized(s['quote'])
                 and normalized(s['quote']) in source and s['inference'].strip()]
    for clause in re.split(r'[。！？；，\n]', q['explanation']):
        claim = normalized(re.sub(r'^\s*(?:原文指出|依据原文|原文[：:])', '', clause))
        if claim and claim not in source and not any(claim in entry for entry in supported):
            return '解析分句缺少可定位原文和推导说明：'+clause[:100]
    return ''
