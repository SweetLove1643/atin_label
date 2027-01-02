import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import requests,threading,secrets,os
P='D:/Project/ATIN/cvat/dev/agy/state/'; env=lambda f:dict(l.strip().split("=",1) for l in open(P+f) if "=" in l); B=SERVER+"/api"
f=P+'server-qc-user2.sh'
if not os.path.exists(f):
    pw='Qc-'+secrets.token_urlsafe(14); r=requests.post(B+'/auth/register',json={"username":"atinlabel_qc_user2","password1":pw,"password2":pw,"email":"qc2@example.invalid","first_name":"QC","last_name":"Two"}); print('register',r.status_code,r.text[:150]); r.raise_for_status(); open(f,'w').write(f'CVAT_USERNAME=atinlabel_qc_user2\nCVAT_PASSWORD={pw}\n')
def ses(f):
    e=env(f); s=requests.Session(); s.post(B+'/auth/login',json={"username":e['CVAT_USERNAME'],"password":e['CVAT_PASSWORD']}).raise_for_status(); s.headers['X-CSRFToken']=next(k.value for k in s.cookies if 'csrf' in k.name); return s
S=[ses('server-qc.sh'),ses('server-qc-user.sh'),ses('server-qc-user2.sh')]; ids=[s.get(B+'/users/self').json()['id'] for s in S]; J=[8,9,10]; a=S[0]
starts={j:a.get(f'{B}/jobs/{j}').json()['start_frame'] for j in J}
for j,u in zip(J,ids): r=a.patch(f'{B}/jobs/{j}',json={'assignee':u}); r.raise_for_status()
lab=[l for l in a.get(B+'/labels?task_id=4').json()['results'] if l['name']=='person'][0]['id']; made={j:[] for j in J}; err=[]
def w(k):
    s,j=S[k],J[k]
    for i in range(20):
        r=s.patch(f'{B}/jobs/{j}/annotations?action=create',json={'version':0,'tags':[],'tracks':[],'shapes':[{'type':'rectangle','frame':starts[j],'label_id':lab,'points':[k,i,k+10,i+10],'occluded':False,'group':0,'source':'manual','attributes':[]}]})
        if r.ok: made[j]+=r.json()['shapes']
        else: err.append((k,r.status_code,r.text[:100]))
T=[threading.Thread(target=w,args=(k,)) for k in range(3)]; [t.start() for t in T]; [t.join() for t in T]
for k,j in enumerate(J):
    m={x['id'] for x in made[j]}; now=[x for x in a.get(f'{B}/jobs/{j}/annotations').json()['shapes'] if x['id'] in m]; print('job',j,'saved',len(now),'own only',all(x['points'][0]==k for x in now))
print('user A on job of user B:',S[1].get(f'{B}/jobs/10/annotations').status_code,'errors',err[:3])
for j in J: # remove only what this test made
    r=a.patch(f'{B}/jobs/{j}/annotations?action=delete',json={'version':0,'tags':[],'tracks':[],'shapes':made[j]}); print('clean',j,r.status_code)
