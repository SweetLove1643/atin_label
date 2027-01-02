# Auto annotation without a pause for MIN minutes, while the speed of another site (OTHER) on the same GPU server is watched.
from ses import *
import time,subprocess,threading,urllib.request
def clean(d): return {k:clean(v) for k,v in d.items() if k not in ('id','intervals')} if isinstance(d,dict) else [clean(v) for v in d] if isinstance(d,list) else d
T=int(os.environ.get('TASK','2')); J=int(os.environ.get('JOB','3')); MIN=float(os.environ.get('MIN','4')); O=os.environ['OTHER']; s=Ses(); r=s.c.request
H={'X-CSRFToken':next(z['value'] for z in s.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}; U=f'{B}/api/jobs/{J}/annotations'; orig=r.get(U).json(); fn=next(f['id'] for f in r.get(B+'/api/lambda/functions').json() if f['id'].startswith('qc_'))
def watch(stop,out):
    while not stop.is_set():
        t=time.time()
        try: urllib.request.urlopen(O,timeout=10).read(); out.append((time.time()-t)*1000)
        except Exception as e: out.append(1e4); print('other site:',e)
        stop.wait(.5)
def gpu(): return subprocess.run(['ssh','server183','nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader'],capture_output=True,text=True).stdout.strip()
def show(n,o): o.sort(); print(f'{n}: other site median {o[len(o)//2]:.0f} ms, p95 {o[int(len(o)*.95)]:.0f}, max {o[-1]:.0f} ({len(o)} requests)',flush=True)
def phase(name,work):
    stop,out=threading.Event(),[]; t=threading.Thread(target=watch,args=(stop,out)); t.start(); work(); stop.set(); t.join(); show(name,out)
def load():
    e=time.time()+MIN*60; n=0; g=[]; sp=[]
    while time.time()<e:
        q=r.post(B+'/api/lambda/requests',headers=H,data={'function':fn,'task':T,'job':J,'existing_labels':'replace_all','threshold':.3}).json()
        while True:
            time.sleep(1.5); x=r.get(f'{B}/api/lambda/requests/{q["id"]}').json(); g.append(gpu()); x.get('speed') and sp.append(x['speed'])
            if x['status'] in ('finished','failed'): break
        n+=x.get('processed_frames') or 0; x['status']=='failed' and print('failed',x['exc_info'][-300:])
    print('images',n,'speed',round(sorted(sp)[len(sp)//2],1) if sp else None,'img/s | GPU samples',g[::max(1,len(g)//8)])
try: print('before',gpu()); phase('quiet',lambda: time.sleep(40)); phase('load',load); print('after',gpu())
finally: print('restore',r.put(U,data=clean(orig),headers=H).status,len(r.get(U).json()['shapes'])==len(orig['shapes'])); s.end()
