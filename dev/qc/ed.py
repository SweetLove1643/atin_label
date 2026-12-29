from ses import *
s=Ses(); r=s.c.request; A=lambda j: r.get(f'{B}/api/jobs/{j}/annotations').json()['shapes']
b=A(8); import time; t=time.time(); g=s.go('/tasks/4/jobs/8',0); g.wait_for_selector('#cvat_canvas_background',timeout=30000); print('canvas after',round(time.time()-t,1)); g.wait_for_timeout(1500); st=lambda: g.inner_text('.cvat-annotation-status-bar').split('\n')[0]; z=lambda: g.inner_text('.cvat-status-bar-zoom')
bg=lambda: g.query_selector('#cvat_canvas_background').bounding_box()
g.mouse.move(700,500); q=bg(); f=((700-q['x'])/q['width'],(500-q['y'])/q['height'])
for _ in range(6): g.mouse.wheel(0,-100)
g.wait_for_timeout(400); q=bg(); f2=((700-q['x'])/q['width'],(500-q['y'])/q['height']); print('zoom',z(),'point under cursor kept',abs(f[0]-f2[0])<.002 and abs(f[1]-f2[1])<.002)
def draw(x1,y1,x2,y2):
    g.click('.cvat-draw-rectangle-control'); g.wait_for_timeout(600); g.click('button:has-text("Shape"):visible'); g.wait_for_timeout(200)
    for x,y in ((x1,y1),(x2,y2)): g.mouse.move(x,y,steps=4); g.mouse.click(x,y)
    g.wait_for_timeout(500)
draw(600,560,760,660); q=bg(); exp=[(600-q['x'])/q['width']*1920,(560-q['y'])/q['height']*1080]; print('after draw:',st())
# failed save must not look saved
g.route('**/api/jobs/8/annotations*',lambda x: x.abort() if x.request.method=='PATCH' else x.continue_()); g.keyboard.press('Control+s'); g.wait_for_timeout(2500); print('blocked save:',st()); s.shot('ed1'); g.unroute('**/api/jobs/8/annotations*')
for n in g.query_selector_all('.ant-notification-notice-close'): n.click()
# drag the new box by 50,30 px
g.mouse.move(680,600); g.wait_for_timeout(300); g.mouse.down(); g.mouse.move(730,630,steps=5); g.mouse.up(); g.wait_for_timeout(500)
g.keyboard.press('Control+s'); g.wait_for_timeout(2500); print('saved:',st()); n=[x for x in A(8) if x['id'] not in {y['id'] for y in b}]; k=1920/q['width']
print('new',[[round(p) for p in x['points']] for x in n],'expected left-top',[round(exp[0]+50*k),round(exp[1]+30*k)])
r.patch(f'{B}/api/jobs/8/annotations?action=delete',data={'version':0,'tags':[],'tracks':[],'shapes':n},headers={'X-CSRFToken':next(c['value'] for c in s.c.cookies() if 'csrf' in c['name']),'Origin':B,'Referer':B+'/'})
g=s.go('/tasks/1/jobs/2',4500); print(g.inner_text('.cvat-annotation-status-bar').replace('\n',' | ')); 
for key in 'wwyu': g.keyboard.press(key); g.wait_for_timeout(1200); print(key,g.inner_text('.cvat-annotation-status-bar').replace('\n',' | ')[:110])
s.end()
