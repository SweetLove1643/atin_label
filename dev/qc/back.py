import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import requests,time,json,os
from urllib.parse import quote
def env(p): return dict(l.strip().split("=",1) for l in open(p) if "=" in l)
e=env("D:/Project/ATIN/cvat/dev/agy/state/server-qc.sh")
class C:
    def __init__(s,b,u,p): s.b=b+'/api'; s.s=requests.Session(); s.s.auth=(u,p)
    def j(s,m,p,**k):
        r=s.s.request(m,(p if p.startswith('http') else s.b+p),**k); assert r.ok,(m,p,r.status_code,r.text[:300]); return r
    def wait(s,rq):
        while (q:=s.j('GET','/requests/'+quote(rq,safe='')).json())['status'] not in('finished','failed'): time.sleep(1)
        return q
    def export(s,kind,i,f):
        q=s.wait(s.j('POST',f'/{kind}/{i}/backup/export?save_images=true').json()['rq_id']); assert q['status']=='finished',q
        open(f,'wb').write(s.j('GET',s.b+q['result_url'].split('/api',1)[1]).content)
    def restore(s,kind,f): 
        q=s.wait(s.j('POST',f'/{kind}/backup',files={('project_file' if kind=='projects' else 'task_file'):open(f,'rb')}).json()['rq_id']); print(' restore',q['status'],(q.get('message') or '')[-300:]); return q.get('result_id')
    def norm(s,pid):
        out=[]
        for t in sorted(s.j('GET',f'/tasks?project_id={pid}').json()['results'],key=lambda t:t['name']):
            L={}; 
            for l in s.j('GET',f"/labels?task_id={t['id']}&page_size=100").json()['results']:
                L[l['id']]=l['name']; [L.__setitem__(x['id'],l['name']+'/'+x['name']) for x in l.get('sublabels',[])]
                [A.__setitem__(a['id'],a['name']) for a in l['attributes']]
            a=s.j('GET',f"/tasks/{t['id']}/annotations").json()
            def n(o):
                if isinstance(o,list): return sorted((n(x) for x in o),key=lambda x:json.dumps(x,sort_keys=True)) if o and isinstance(o[0],dict) else o
                if isinstance(o,dict): return {k:(L[v] if k=='label_id' else A[v] if k=='spec_id' else round(v,4) if isinstance(v,float) else n(v)) for k,v in o.items() if k not in('id','version','score')}
                return o
            m=s.j('GET',f"/tasks/{t['id']}/data/meta").json(); js=s.j('GET',f"/jobs?task_id={t['id']}&page_size=100").json()['results']
            out.append((t['name'],n(a),[f['name'] for f in m['frames']],sorted((x['type'].replace('consensus_',''),x['start_frame'],x['stop_frame'],x['stage'],x['state']) for x in js)))
        return out
A={}
old=C('http://127.0.0.1:8089','olduser','old-local-only'); new=C(SERVER,e['CVAT_USERNAME'],e['CVAT_PASSWORD'])
o=old.norm(1); n=new.norm(2); print('old->new identical',o==n)
if o!=n:
    for x,y in zip(o,n):
        for i in range(4):
            if x[i]!=y[i]: print(i,str(x[i])[:500],'\n',str(y[i])[:500])
new.export('projects',2,'fromnew.zip'); r=old.restore('projects','fromnew.zip')
if r: b=old.norm(r); print('new->old identical',b==n); [print(i,str(x[i])[:400],'\n',str(y[i])[:400]) for x,y in zip(n,b) for i in range(4) if x[i]!=y[i]]
new.export('tasks',1,'fromnew_t.zip'); print('autolabelled task to old:'); old.restore('tasks','fromnew_t.zip')
