import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import os,sys,time,json,hashlib,glob,requests
U=SERVER+"/api"; s=requests.Session()
def c(m,p,ok=True,**k):
    t=time.time(); r=s.request(m,U+p,timeout=300,**k)
    print(f"{m:6} {p[:60]:60} {r.status_code} {time.time()-t:.2f}s",'' if r.ok else r.text[:300],flush=True)
    if ok: assert r.ok
    try: return r.json()
    except Exception: return r.text
s.headers['X-CSRFToken']=''
c('POST','/auth/login',json={"username":os.environ["CVAT_USERNAME"],"password":os.environ["CVAT_PASSWORD"]})
s.headers['X-CSRFToken']=s.cookies.get('csrftoken') or next((k.value for k in s.cookies if 'csrf' in k.name),'')
sysi=c('GET','/lambda/hub/system'); print(json.dumps(sysi)[:500])
raw=open('person.pt','rb').read()
u=c('POST','/lambda/hub/uploads?filename=person.pt&expected_sha256='+hashlib.sha256(raw).hexdigest(),data=raw,headers={'Content-Type':'application/octet-stream'})
i=c('POST',f"/lambda/hub/uploads/{u['upload_id']}/inspect",json={}); print(json.dumps(i)[:700])
m=c('POST','/lambda/hub/models',json={"upload_id":u['upload_id'],"project":"qc","arch":"yolo26","purpose":"person","display_name":"QC person","conf":0.5,"imgsz":1280}); print(json.dumps(m)[:500])
f=c('GET','/lambda/functions'); print(json.dumps(f)[:600])
fid=f[0]['id']
t=c('POST','/tasks',json={"name":"QC autolabel","labels":[{"name":"person","type":"rectangle"}],"segment_size":20})['id']
files=sorted(glob.glob('*.jpg'))
r=c('POST',f'/tasks/{t}/data',data={"image_quality":80,"use_cache":"true"},files=[(f"client_files[{n}]",(x,open(x,'rb'))) for n,x in enumerate(files)])
rq=r['rq_id']
while True:
    q=c('GET','/requests/'+rq.replace('&','%26').replace('=','%3D'))
    if q['status'] in('finished','failed'): print(q['status'],q.get('message')); break
    time.sleep(1)
one=c('POST',f'/lambda/functions/{fid}',json={"task":t,"frame":0,"mapping":{"person":{"name":"person"}}}); print(json.dumps(one)[:400])
for k in range(2):
    t0=time.time(); r=c('POST','/lambda/requests',json={"function":fid,"task":t,"cleanup":True,"mapping":{"person":{"name":"person"}}}); j=r['id']
    while True:
        q=c('GET','/lambda/requests/'+j)
        if q['status'] in('finished','failed'): break
        time.sleep(.5)
    a=c('GET',f'/tasks/{t}/annotations'); print('RUN',k,q['status'],q.get('exc_info','') or '',f"{time.time()-t0:.1f}s total",len(a['shapes']),'shapes',{x['source'] for x in a['shapes']})
json.dump(a,open('ann.json','w')); json.dump({"task":t,"fid":fid,"model":m},open('ids.json','w'))
