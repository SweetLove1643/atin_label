# Uses the editor like a person for MIN minutes (default 30) and watches memory and speed. The labels are put back.
from ses import *
def clean(d): return {k:clean(v) for k,v in d.items() if k not in ('id','intervals')} if isinstance(d,dict) else [clean(v) for v in d] if isinstance(d,list) else d
import time,random
J=int(os.environ.get('JOB','3')); T=int(os.environ.get('TASK','2')); MIN=float(os.environ.get('MIN','30')); s=Ses(); g=s.g; r=s.c.request
H={'X-CSRFToken':next(z['value'] for z in s.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}; U=f'{B}/api/jobs/{J}/annotations'; orig=r.get(U).json()
cdp=s.c.new_cdp_session(g); cdp.send('Performance.enable'); cdp.send('HeapProfiler.enable'); job=r.get(f'{B}/api/jobs/{J}').json(); a,z=job['start_frame'],job['stop_frame']
def heap(): cdp.send('HeapProfiler.collectGarbage'); m={x['name']:x['value'] for x in cdp.send('Performance.getMetrics')['metrics']}; return round(m['JSHeapUsedSize']/1e6),int(m['Nodes'])
bar=lambda: g.inner_text('.cvat-annotation-status-bar'); cur=lambda: int(re.search(r'Frame (\d+)',bar())[1])
try:
    g.goto(f'{B}/tasks/{T}/jobs/{J}'); g.wait_for_selector('#cvat_canvas_background',timeout=30000); g.wait_for_timeout(2000); t0=time.time(); last=0; n=0; sp=[]; d=1; stuck=0; random.seed(1)
    while time.time()-t0<MIN*60:
        for _ in range(20):
            k=cur(); d=-1 if k>=z-a+1 else 1 if k<=1 else d; t=time.time(); g.keyboard.press('f' if d>0 else 'd'); n+=1
            while cur()==k and time.time()-t<3: g.wait_for_timeout(5)
            stuck+=cur()==k
            sp.append((time.time()-t)*1000); g.wait_for_timeout(random.randint(80,300))
        x,y=random.randint(350,700),random.randint(300,500); g.keyboard.press('n'); g.wait_for_timeout(200); g.mouse.click(x,y); g.mouse.move(x+90,y+70); g.mouse.click(x+90,y+70); g.wait_for_timeout(300)
        g.mouse.wheel(0,-200); g.wait_for_timeout(150); g.mouse.wheel(0,200)
        if random.random()<.5: g.keyboard.press('Control+z')
        if random.random()<.3: g.keyboard.press('Control+s'); g.wait_for_timeout(800)
        m=int((time.time()-t0)/60)
        if m>=last: h,nodes=heap(); sp.sort(); print(f'{m:2d} min | {n} frames | heap {h} MB | nodes {nodes} | change median {sp[len(sp)//2]:.0f} p95 {sp[int(len(sp)*.95)]:.0f} ms |',bar().replace(chr(10),' ')[:60],flush=True); sp=[]; last=m+3
    print('images that did not change',stuck)
finally: print('restore',r.put(U,data=clean(orig),headers=H).status,len(r.get(U).json()['shapes'])==len(orig['shapes'])); s.end()
