import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import requests,time,io
P='D:/Project/ATIN/cvat/dev/agy/state/'; env=lambda f:dict(l.strip().split("=",1) for l in open(P+f) if "=" in l); B=SERVER+"/api"
def ses(f):
    e=env(f); s=requests.Session(); s.post(B+'/auth/login',json={"username":e['CVAT_USERNAME'],"password":e['CVAT_PASSWORD']}).raise_for_status(); s.headers['X-CSRFToken']=next(k.value for k in s.cookies if 'csrf' in k.name); return s
s=ses('server-qc.sh'); u=ses('server-qc-user.sh')
F={x['id']:x for x in s.get(B+'/lambda/functions').json()}; print({k:(v['kind'],v.get('supports_text_prompts')) for k,v in F.items()})
sam=next((k for k,v in F.items() if v['kind']=='interactor'),None); txt=next((k for k,v in F.items() if v.get('supports_text_prompts')),None)
def call(f,**d):
    t=time.time(); r=s.post(f'{B}/lambda/functions/{f}',json=d); return r,round(time.time()-t,2)
def info(j):
    j=j if isinstance(j,dict) else j[0]; return str({k:(v if not isinstance(v,list) else f'list {len(v)} {str(v)[:90]}') for k,v in j.items()})[:330]
if sam:
    for name,d in (('point',dict(pos_points=[[1190,900]],neg_points=[])),('2nd point, same frame',dict(pos_points=[[1190,900],[1190,1100]],neg_points=[])),('with negative',dict(pos_points=[[1190,900]],neg_points=[[1700,800]])),('box',dict(pos_points=[],neg_points=[],obj_bbox=[[1100,730],[1400,1250]]))):
        r,t=call(sam,task=1,job=2,frame=20,**d); print('SAM',name,r.status_code,t,'s',info(r.json()) if r.ok else r.text[:250])
if txt:
    lab=s.get(B+'/labels?task_id=1').json()['results'][0]['name']
    for pr in (['bus'],['person with sunglasses','bus'],['x']*11):
        r,t=call(txt,task=1,job=2,frame=20,text_prompts=pr,mapping={p:{'name':lab,'attributes':{}} for p in pr}); print('TEXT',pr[:2],r.status_code,t,'s',[(x.get('label'),x.get('confidence') or x.get('score'),[round(p) for p in x['points']][:4]) for x in r.json()][:4] if r.ok else r.text[:200])
    r=s.post(f'{B}/lambda/functions/qc_model_yolo26_person',json=dict(task=1,job=2,frame=20,text_prompts=['bus'])); print('prompts on other model',r.status_code)
