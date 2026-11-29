"""Explicit small live check; do not run as part of automated tests."""
import getpass,json,os,shutil,sys
from fastapi.testclient import TestClient
from backend.api.web_server import app,BASE
from backend.storage import accounts
from backend.models import model_service as service

if __name__=='__main__':
    out=BASE.parent/'进度与汇报'/(sys.argv[1] if len(sys.argv)>1 else '2026-11-27_模型接入验证');out.mkdir(parents=True,exist_ok=True)
    source=service.root();target=BASE.parent.parent/'tmp/graduation_nov/model_live_data'
    shutil.rmtree(target,ignore_errors=True);(target/'.secrets').mkdir(parents=True)
    if (source/'accounts.sqlite3').exists():
        shutil.copyfile(source/'accounts.sqlite3',target/'accounts.sqlite3')
        shutil.copyfile(source/'.secrets/credentials.sqlite3',target/'.secrets/credentials.sqlite3')
        signin=dict(username=input('用户名：'),password=getpass.getpass('密码：'))
    else:
        shutil.copyfile(service.legacy_path(),target/'.secrets/providers.json')
        signin=dict(username=accounts.DEFAULT_ADMIN,password=accounts.DEFAULT_PASSWORD)
    os.environ['COURSEWORK_DATA_DIR']=str(target)
    c=TestClient(app)
    r=c.post('/api/auth/login',json=signin)
    if r.status_code!=200:raise SystemExit(r.json().get('detail'))
    user_id=c.get('/api/auth/me').json()['user']['id']
    d=c.post('/api/library/import?filename=自编电路验证.pptx',content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
    config=dict(session=d['session'],ids=[d['points'][0]['id']],count=1,question_type='short_answer',difficulty='standard',provider='deepseek')
    report=dict(date='2026-11-27',fixture='自编样例一个知识点；隔离数据副本；按账号解密密钥；不是人工质量评价',checks=[])
    for endpoint in ['cards','generate']:
        r=c.post('/api/models/'+endpoint,json=config)
        report['checks'].append(dict(operation=endpoint,status=r.status_code,result=r.json()))
        print(endpoint,r.status_code, 'success' if r.status_code==200 else r.json().get('detail'))
        if r.status_code!=200:break
        token=r.json().get('call_id') or r.json()['model']['call_id']
        (out/(endpoint+'_调用记录.json')).write_text(json.dumps(service.audit(token,user_id),ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'真实调用验证.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
