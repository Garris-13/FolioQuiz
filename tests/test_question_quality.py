import unittest

from backend.models.question_quality import review_issue
from backend.models.coverage_agent import Workspace

SOURCE='电阻串联：流过各个元件的电流相同，各段电压之和等于总电压。'


class ReviewQualityTests(unittest.TestCase):
    def question(self, **changes):
        return dict(dict(source_text=SOURCE,level='understand',question_type='judge',
                         stem='在电阻串联电路中，各段电压之和等于总电压。',explanation='各段电压之和等于总电压。'),**changes)

    def test_verbatim_judgment_cannot_pass_as_understanding(self):
        self.assertTrue(review_issue(self.question(),{'student_step':'学生辨析这个命题'}))
        self.assertFalse(review_issue(self.question(level='recall'),{}))

    def test_extra_conclusion_needs_its_own_support(self):
        q=self.question(level='recall',explanation='各段电压之和等于总电压，各段电压按电阻分配。')
        self.assertIn('各段电压按电阻分配',review_issue(q,{}))
        forged={'claim':'各段电压按电阻分配','quote':'电压与阻值成正比','inference':'按比例分压'}
        self.assertTrue(review_issue(q,{'supports':[forged]}))

    def test_application_can_use_new_values_and_a_derivation(self):
        q=self.question(level='apply',question_type='short_answer',stem='两段压降为2V和3V，总压降多少？',explanation='总电压为2+3=5V。')
        self.assertFalse(review_issue(q,{'student_step':'将两段压降相加','supports':[
            dict(claim='总电压为2+3=5V',quote='各段电压之和等于总电压',inference='将题设中的2V与3V相加')]}))

    def test_tool_review_reports_override_to_next_step(self):
        ws=Workspace(
            [dict(id='K1',name='串联',evidence=[dict(order=1,page=1,text=SOURCE)])],1,'understand',{},'standard')
        ws.slots[1]=dict(version=1,question=self.question())
        _,note=ws.review_questions(dict(items=[dict(slot=1,verdict='keep',reason='通过',student_step='辨析')]),'test')
        self.assertIn('需重写',note)
        self.assertTrue(ws.pending(1))
