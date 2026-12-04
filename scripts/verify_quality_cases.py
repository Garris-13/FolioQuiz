"""Run two live coverage-agent cases using the user's configured DeepSeek account."""
from datetime import datetime
from getpass import getpass
import json
from pathlib import Path

from backend.api.web_server import BASE
from backend.coursework.engine import extract
from backend.models import coverage_agent, model_service as service
from backend.storage import accounts


def main():
    dest=BASE.parent/'进度与汇报'/('覆盖组卷质量实测_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
    dest.mkdir()
    cases=[('数字电路.pptx',['建立时间','保持时间'],'understand',{'short_answer':2}),
           ('电路基础.pptx',['电阻串联'],'apply',{'short_answer':1})]
    def save(name,obj):
        (dest/(name+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    save('预设条件',dict(cases=cases,criteria=['理解要求区分时钟沿前后，不可只照读','应用要求用给定数值或新条件推导','答案与解析逐项可由题设和所引原文支持']))
    user,dek=accounts.authenticate(input('本机课件系统用户名 [test]：').strip() or 'test',getpass('课件系统密码：'))
    owner=service.Principal(user['id'],dek)
    catalog=service.catalog(owner,'deepseek')
    if catalog['warning']:raise RuntimeError(catalog['warning'])
    model=catalog['default']
    for file,names,level,quotas in cases:
        try:
            data=extract(BASE/'样例'/file)
            points=[p for p in data['points'] if p['name'] in names]
            assert len(points)==len(names)
            for p in points:
                e=p['evidence'][0]
                p.update(status='confirmed',chapter=e['title'],core=e['text'],conditions='')
            questions,trace,_=service.with_selection(owner,'deepseek',model,'off',coverage_agent.run,
                    points,sum(quotas.values()),level,quotas,'standard')
            save(level,dict(model=model,points=points,questions=questions,trace=trace))
            print(level,trace['status'],len(questions),flush=True)
        except Exception as exc:
            save(level,dict(error=str(exc)))
    print('测试结束，记录位于',dest)
if __name__=='__main__':
    try:main()
    except Exception as exc:print('测试未完成',exc)
    input('回车关闭')
