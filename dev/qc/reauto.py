# Auto-labeling from this image to image N, the "keep" key and the undo of suggestions, on a QC job.
from ses import *
def clean(d): return {k:clean(v) for k,v in d.items() if k not in ('id','intervals')} if isinstance(d,dict) else [clean(v) for v in d] if isinstance(d,list) else d
import time
J=int(os.environ.get('JOB','2')); T=int(os.environ.get('TASK','1')); MODEL=os.environ.get('MODEL','QC person'); s=Ses(); g=s.g; r=s.c.request
H={'X-CSRFToken':next(z['value'] for z in s.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}; U=f'{B}/api/jobs/{J}/annotations'
get=lambda: r.get(U).json(); cnt=lambda d: {f:sum(z['frame']==f for z in d['shapes']) for f in sorted({z['frame'] for z in d['shapes']})}
bar=lambda: g.inner_text('.cvat-annotation-status-bar').replace('\n',' ')
orig=get(); job=r.get(f'{B}/api/jobs/{J}').json(); F=job['start_frame']; label=r.get(f'{B}/api/labels?job_id={J}').json()['results'][0]['id']
def shape(f,src,p,score=1): return {'type':'rectangle','frame':f,'label_id':label,'group':0,'source':src,'occluded':False,'outside':False,'z_order':0,'rotation':0,'points':p,'attributes':[],'score':score}
put=lambda shapes: r.put(U,data={'version':0,'tags':[],'tracks':[],'shapes':shapes},headers=H).status
def frame(k): 
    i=g.locator('.cvat-player-frame-selector input').first; i.fill(str(k)); i.press('Enter'); g.evaluate('document.activeElement.blur()'); g.wait_for_timeout(700)
def run(stop,mode,thr='0.02'):
    g.click('.cvat-tools-control'); g.wait_for_timeout(500); g.click('.ant-tabs-tab:has-text("Auto-labeling")'); g.wait_for_timeout(300)
    P='.cvat-tools-control-popover-content '
    if not g.query_selector('.cvat-reauto-range-stop-input'): g.click(P+'.cvat-reauto-range-select'); g.click('.ant-select-item-option:has-text("From this image")')
    i=g.locator('.cvat-reauto-range-stop-input input'); i.fill(str(stop)); i.press('Tab')
    g.click(P+'.cvat-reauto-mode-select'); g.click(f'.ant-select-item-option:has-text("{mode}")'); g.wait_for_timeout(300)
    m=g.locator(P+'.cvat-run-model-content .ant-select').first
    if MODEL not in m.inner_text(): m.click(); g.click(f'.ant-select-item-option:has-text("{MODEL}")'); g.wait_for_timeout(500)
    i=g.locator(P+'.cvat-detector-runner-threshold-wrapper input'); i.fill(thr); i.press('Tab'); s.shot('ra-form'); g.click(P+'.cvat-inference-run-button')
    g.wait_for_selector('.cvat-reauto-range-modal',timeout=5000)
def done(): g.wait_for_selector('.cvat-reauto-range-modal',state='detached',timeout=60000); g.wait_for_timeout(1200); return g.inner_text('.cvat-reauto-range-notification').replace('\n',' | ')
try:
    print('prepare',put([shape(F,'auto',[5,5,50,50],.9),shape(F+1,'manual',[10,10,60,60]),shape(F+1,'auto',[5,5,50,50],.3),shape(F+9,'auto',[5,5,50,50],.9)]))
    g.goto(f'{B}/tasks/{T}/jobs/{J}'); g.wait_for_selector('#cvat_canvas_background',timeout=30000); g.wait_for_timeout(1500); frame(F)
    t=time.time(); run(F+4,'Replace untouched'); s.shot('ra-run'); print('run',done(),round(time.time()-t,1),'s'); d=get(); print('after',cnt(d),'| manual kept',sum(z['source']=='manual' for z in d['shapes']),'| old auto left on',[z['frame'] for z in d['shapes'] if z['points'][:2]==[5,5]],'|',bar()); s.shot('ra-done')
    g.click('.cvat-reauto-range-undo-button'); g.wait_for_timeout(3000); print('undo',cnt(get()),'|',bar())
    run(F+19,'Only add missing'); g.wait_for_function("()=>!document.querySelector('.cvat-reauto-range-cancel-button').disabled"); g.click('.cvat-reauto-range-cancel-button',timeout=5000); print('stop',done(),cnt(get()),'|',bar()); g.click('.cvat-reauto-range-undo-button') if g.query_selector('.cvat-reauto-range-undo-button') else None; g.wait_for_timeout(2500)
    # keep a low-confidence object, then reopen the job
    print('prepare',put([shape(F,'auto',[300,300,500,500],.2),shape(F,'auto',[600,300,800,500],.3)])); g.reload(); g.wait_for_selector('#cvat_canvas_background',timeout=30000); g.wait_for_timeout(1500); frame(F); print('low',bar())
    g.keyboard.press('w'); g.wait_for_timeout(400); g.keyboard.press('y'); g.wait_for_timeout(700); print('after y',bar()); g.keyboard.press('Control+s'); g.wait_for_timeout(2000)
    print('saved',sorted(z['source'] for z in get()['shapes'])); g.reload(); g.wait_for_selector('#cvat_canvas_background',timeout=30000); g.wait_for_timeout(1500); frame(F); print('reopened',bar())
finally:
    print('restore',r.put(U,data=clean(orig),headers=H).status,len(get()['shapes'])==len(orig['shapes'])); s.end()
