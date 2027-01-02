import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import requests,time,threading
e=dict(l.strip().split("=",1) for l in open("D:/Project/ATIN/cvat/dev/agy/state/server-qc.sh") if "=" in l); B=SERVER+"/api"
def ses():
    s=requests.Session(); s.post(B+'/auth/login',json={"username":e['CVAT_USERNAME'],"password":e['CVAT_PASSWORD']}).raise_for_status(); s.headers['X-CSRFToken']=next(k.value for k in s.cookies if 'csrf' in k.name); return s
s=ses(); jobs=[j['id'] for j in s.get(B+'/jobs?task_id=2').json()['results']]; print(jobs)
for n in (1,3):
    L={}
    def w(j):
        c=ses()
        for i in range(15):
            for name,url in (('annotations',f'/jobs/{j}/annotations'),('chunk',f'/jobs/{j}/data?type=chunk&index={i%3}&quality=compressed'),('meta',f'/jobs/{j}/data/meta')):
                t=time.time(); r=c.get(B+url); r.raise_for_status(); L.setdefault(name,[]).append(time.time()-t)
            t=time.time(); r=c.patch(f'{B}/jobs/{j}/annotations?action=create',json={'version':0,'tags':[],'tracks':[],'shapes':[]}); r.raise_for_status(); L.setdefault('save',[]).append(time.time()-t)
    T=[threading.Thread(target=w,args=(j,)) for j in jobs[:n]]; [t.start() for t in T]; [t.join() for t in T]
    print(n,'users',{k:(round(sorted(v)[len(v)//2]*1000),round(max(v)*1000)) for k,v in L.items()},'ms median,max')
