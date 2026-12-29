from ses import *
import json
s=Ses(); r=s.c.request
def shapes(): return r.get(B+'/api/jobs/8/annotations').json()['shapes']
b=shapes(); g=s.go('/tasks/4/jobs/8',6000)
pass
g.click('.cvat-draw-rectangle-control'); g.wait_for_timeout(900); s.shot('k1a'); g.click('button:has-text("Shape"):visible',timeout=5000); g.wait_for_timeout(400)
bx=g.query_selector('#cvat_canvas_background').bounding_box(); x,y,w,h=bx['x'],bx['y'],bx['width'],bx['height']
g.mouse.move(x+w*.3,y+h*.3); g.mouse.click(x+w*.3,y+h*.3); g.mouse.move(x+w*.45,y+h*.5,steps=6); g.mouse.click(x+w*.45,y+h*.5); g.wait_for_timeout(700)
n1=len(g.query_selector_all('.cvat_canvas_shape')); g.keyboard.press('Control+s'); g.wait_for_timeout(2500); a=shapes(); print('api before',len(b),'after',len(a),'canvas',n1)
g.reload(); g.wait_for_timeout(6000); print('canvas after F5',len(g.query_selector_all('.cvat_canvas_shape'))); s.shot('k1b')
new=[q for q in a if q['id'] not in {z['id'] for z in b}]; print([(q['type'],[round(p) for p in q['points']],q['source']) for q in new]); s.end()
