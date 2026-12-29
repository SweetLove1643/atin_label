# Suggestions of the applied model in the editor. FAKE=1 adds the v1.2 fields to answers of an older server.
from ses import *
import json,time
MODEL='qc_model_yolo26_person'; J=int(os.environ.get('JOB','2')); T=int(os.environ.get('TASK','1')); s=Ses(); g=s.g; r=s.c.request; calls=[]
if os.environ.get('FAKE'):
    def job(x):
        a=x.fetch(); d=a.json(); d.update(model_code='12345',effective_model_code='12345') if 'id' in d else None; x.fulfill(response=a,json=d)
    def fn(x):
        a=x.fetch(); d=a.json(); [f.update(code='12345') for f in d if f['id'].endswith(MODEL) or f['name']==MODEL]; x.fulfill(response=a,json=d)
    g.route(re.compile(r'/api/jobs/\d+(\?.*)?$'),lambda x: job(x) if x.request.method=='GET' else x.continue_()); g.route(re.compile(r'/api/lambda/functions(\?.*)?$'),fn)
if os.environ.get('BOXES'):
    LB=r.get(f'{B}/api/labels?job_id={J}').json()['results'][0]['id']
    def ans(x):
        k=json.loads(x.request.post_data)['frame']; time.sleep(.2); x.fulfill(json={'version':0,'tags':[],'tracks':[],'shapes':[{'type':'rectangle','frame':k,'label_id':LB,'group':0,'source':'auto','occluded':False,'outside':False,'z_order':0,'rotation':0,'points':p,'attributes':[],'score':c} for p,c in (([200,200,400,500],.9),([500,250,700,600],.8),([800,300,1000,700],.7),([1200,400,1400,900],.6))]})
    g.route(re.compile(r'/api/lambda/functions/[^/?]+(\?.*)?$'),ans)
g.on('request',lambda q: '/lambda/functions/' in q.url and calls.append(time.time()))
A=lambda: r.get(f'{B}/api/jobs/{J}/annotations').json()['shapes']; N='.cvat-model-suggestion'
AP='.cvat-annotation-header-apply-suggestions-button'; RJ='.cvat-annotation-header-reject-suggestions-button'
n=lambda: len(g.query_selector_all('g'+N)); lab=lambda: g.inner_text(AP); st=lambda: g.inner_text('.cvat-annotation-status-bar').split('\n')[0]
objs=lambda: int(re.search(r'Objects: (\d+)',g.inner_text('.cvat-annotation-status-bar'))[1])
def frame(k): 
    i=g.locator('.cvat-player-frame-selector input').first; i.fill(str(k)); i.press('Enter'); g.evaluate('document.activeElement.blur()'); g.wait_for_timeout(700)
def ready(t=30000):
    g.wait_for_function("()=>!document.querySelector('.cvat-model-suggestions-state-running')",timeout=t); g.wait_for_timeout(300)
before=A(); g.goto(f'{B}/tasks/{T}/jobs/{J}'); g.wait_for_selector('#cvat_canvas_background',timeout=30000); t=time.time(); g.wait_for_selector(AP); ready(); print('first answer',round(time.time()-t,1),'s |',lab(),'shapes',n(),'objects',objs(),st())
best=r.get(f'{B}/api/jobs/{J}').json()['start_frame']+1; frame(best); ready()
print('frame',best,lab()); s.shot('sg1'); o=objs(); c=n(); print('unsaved state before accepting:',st())
# click one suggestion: on its outline
def edge(i=0): return g.evaluate("i=>{const e=document.querySelectorAll('g.cvat-model-suggestion')[i].querySelector('rect');const b=e.getBoundingClientRect();return [b.x+b.width*0.3,b.y,b.width,b.height]}",i)
x,y,_,_=edge(); g.mouse.move(x,y); g.wait_for_timeout(200); print('hover',len(g.query_selector_all('.cvat-model-suggestion-hovered'))); g.mouse.click(x,y); g.wait_for_timeout(900); print('click one: suggestions',c,'->',n(),'objects',o,'->',objs(),st())
g.keyboard.press('Control+z'); g.wait_for_timeout(700); print('undo: objects',objs(),'suggestions',n()); g.keyboard.press('Control+y'); g.wait_for_timeout(600)
# zoom, then the click must still hit
g.mouse.move(700,450); [g.mouse.wheel(0,-100) for _ in range(3)]; g.wait_for_timeout(500); q=objs(); m=n()
for i in range(m):
    x,y,w,h=edge(i)
    if 60<x<1100 and 110<y<850: g.mouse.click(x,y); g.wait_for_timeout(800); break
print('click after zoom: suggestions',m,'->',n(),'objects',q,'->',objs())
frame(best+1); ready(); f=len(calls); frame(best); ready(); print('back: suggestions',n(),'new calls',len(calls)-f)
frame(best+1); ready(); a,b=n(),objs(); g.click(AP) if a else None; g.wait_for_timeout(900); print('apply all',a,'objects',b,'->',objs(),'left',n()); g.keyboard.press('Control+z'); g.wait_for_timeout(600); print('undo one step',objs())
frame(best+2); ready(); a,b=n(),objs(); g.keyboard.press('Shift+R'); g.wait_for_timeout(500); print('reject all',a,'->',n(),'objects',b,objs())
f=len(calls); t=time.time(); [ (g.keyboard.press('f'),g.wait_for_timeout(60)) for _ in range(6)]; g.wait_for_timeout(1500); ready(); print('6 fast frames: calls',len(calls)-f)
g.keyboard.press('Control+s'); g.wait_for_timeout(2500); after=A(); ids={z['id'] for z in before}; new=[z for z in after if z['id'] not in ids]; print('saved',st(),'new shapes',len(new),[(z['source'],round(z['score'],2),z['frame']) for z in new])
if new: print('clean up',r.patch(f'{B}/api/jobs/{J}/annotations?action=delete',data={'version':0,'tags':[],'tracks':[],'shapes':new},headers={'X-CSRFToken':next(z['value'] for z in s.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}).status, len(A())==len(before))
s.end()
