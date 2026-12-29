from ses import *
import time
s=Ses(); g=s.go('/tasks/2/jobs/3',5000); c=s.c.new_cdp_session(g); c.send('Performance.enable'); H=lambda: round(next(m['value'] for m in c.send('Performance.getMetrics')['metrics'] if m['name']=='JSHeapUsedSize')/1e6)
t0=time.time(); lat=[]; n=0; print('heap MB',H())
while time.time()-t0<75:
    a=g.input_value('.cvat-player-frame-selector input'); t=time.time(); g.keyboard.press('f' if (n//60)%2==0 else 'd')
    try: g.wait_for_function("v=>document.querySelector('.cvat-player-frame-selector input').value!=v",arg=a,timeout=8000); lat.append(time.time()-t)
    except Exception: print('stuck at',a)
    n+=1
    if n%80==0: c.send('HeapProfiler.collectGarbage'); print(n,'frames heap',H())
lat.sort(); print('frame change median',round(lat[len(lat)//2]*1000),'ms p95',round(lat[int(len(lat)*.95)]*1000),'ms max',round(lat[-1]*1000)); s.end()
