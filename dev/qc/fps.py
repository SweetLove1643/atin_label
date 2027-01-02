# Frame rate while zooming and panning an image with many boxes, on a QC job (the labels are put back at the end).
from ses import *
def clean(d): return {k:clean(v) for k,v in d.items() if k not in ('id','intervals')} if isinstance(d,dict) else [clean(v) for v in d] if isinstance(d,list) else d
J=int(os.environ.get('JOB','3')); T=int(os.environ.get('TASK','2')); s=Ses(); g=s.g; r=s.c.request
H={'X-CSRFToken':next(z['value'] for z in s.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}; U=f'{B}/api/jobs/{J}/annotations'
orig=r.get(U).json(); F=r.get(f'{B}/api/jobs/{J}').json()['start_frame']; label=r.get(f'{B}/api/labels?job_id={J}').json()['results'][0]['id']
m=r.get(f'{B}/api/jobs/{J}/data/meta').json()['frames'][0]; W,Hh=m['width'],m['height']
REC="""async(ms)=>{const o=[];let p=performance.now();const e=p+ms;while(p<e){await new Promise(requestAnimationFrame);const n=performance.now();o.push(n-p);p=n}o.sort((a,b)=>a-b);return [o.length/(ms/1000),o[Math.floor(o.length*.95)],o[o.length-1]]}"""
try:
    for n in (100,500,1000,2000):
        c=int(n**.5)+1; w,h=W/c,Hh/c
        sh=[{'type':'rectangle','frame':F,'label_id':label,'group':0,'source':'manual','occluded':False,'outside':False,'z_order':0,'rotation':0,'attributes':[],'points':[i%c*w+1,i//c*h+1,i%c*w+w*.8,i//c*h+h*.8]} for i in range(n)]
        r.put(U,data={'version':0,'tags':[],'tracks':[],'shapes':sh},headers=H); g.goto(f'{B}/tasks/{T}/jobs/{J}'); g.wait_for_function("n=>document.querySelectorAll('.cvat_canvas_shape').length>=n",arg=n,timeout=60000); g.wait_for_timeout(1500); g.mouse.move(600,450); out=[]
        for name,act in (('zoom',lambda i:g.mouse.wheel(0,-100 if i//8%2==0 else 100)),('pan',None)):
            g.evaluate("f=>{window.__r=(0,eval)('('+f+')')(3000)}",REC)
            if name=='pan': g.mouse.down(button='middle')
            for i in range(40):
                act(i) if act else g.mouse.move(600+(i%10)*12,450+(i%7)*9); g.wait_for_timeout(60)
            if name=='pan': g.mouse.up(button='middle')
            f,p,x=g.evaluate('window.__r'); out.append(f'{name}: {f:.0f} fps, p95 {p:.0f} ms, max {x:.0f} ms')
        print(n,'boxes |',' | '.join(out))
finally: print('restore',r.put(U,data=clean(orig),headers=H).status,len(r.get(U).json()['shapes'])==len(orig['shapes'])); s.end()
