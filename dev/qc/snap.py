import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import requests,time,json,io,zipfile
env=lambda p="D:/Project/ATIN/cvat/dev/agy/state/server-qc.sh": dict(l.strip().split("=",1) for l in open(p) if "=" in l); B=SERVER
B+='/api'; e=env(); s=requests.Session(); s.post(B+'/auth/login',json={"username":e['CVAT_USERNAME'],"password":e['CVAT_PASSWORD']}).raise_for_status(); s.headers['X-CSRFToken']=next(k.value for k in s.cookies if 'csrf' in k.name)
T=1; ann=lambda t=T: s.get(f'{B}/tasks/{t}/annotations').json()['shapes']; key=lambda a: sorted((x['frame'],tuple(x['points']),x['source'],round(x['score'],4)) for x in a)
before=key(ann()); print('before',len(before))
r=s.post(B+'/lambda/requests',json={"function":"qc_model_yolo26_person","task":T,"cleanup":True,"threshold":0.25,"mapping":{"person":{"name":"person"}}}); j=r.json()['id']
while (q:=s.get(B+'/lambda/requests/'+j).json())['status'] not in('finished','failed'): time.sleep(.5)
a=ann(); print(q['status'],len(a),'scores',sorted(round(x['score'],3) for x in a)[:6])
L=s.get(B+f'/lambda/snapshots?task={T}').json(); print(len(L),{k:L[0][k] for k in('id','function_id','annotations_changed','counts')})
r=s.post(B+f"/lambda/snapshots/{L[0]['id']}/restore",json={"task":T}); print('restore',r.status_code,r.json()); print('same as before',key(ann())==before)
r=s.post(B+f"/lambda/snapshots/{r.json()['backup_snapshot_id']}/restore",json={"task":T}); print('undo restore',r.status_code,len(ann()))
r=s.post(B+f'/tasks/{T}/backup/export?save_images=true&filename=x.zip'); rq=r.json()['rq_id']
from urllib.parse import quote
while (q:=s.get(B+'/requests/'+quote(rq,safe='')).json())['status'] not in('finished','failed'): time.sleep(1)
print('backup',q['status'],q.get('message')); z=s.get(q['result_url']).content; open('qc_backup.zip','wb').write(z); an=json.loads(zipfile.ZipFile(io.BytesIO(z)).read('annotations.json')); print('scores in backup',sorted({round(x.get('score',-1),3) for v in an for x in v['shapes']})[:6])
