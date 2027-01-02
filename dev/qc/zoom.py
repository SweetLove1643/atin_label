# The zoom stays between images and after reopening the job; "reset zoom" and "fit" still work.
from ses import *
J=int(os.environ.get('JOB','3')); T=int(os.environ.get('TASK','2')); s=Ses(); g=s.g
z=lambda: re.search(r'Zoom (\d+)%',g.inner_text('.cvat-annotation-status-bar'))[1]; pos=lambda: [round(x) for x in g.evaluate("()=>{const b=document.querySelector('#cvat_canvas_background').getBoundingClientRect();return [b.x,b.y,b.width]}")]
def op(): g.goto(f'{B}/tasks/{T}/jobs/{J}'); g.wait_for_selector('#cvat_canvas_background',timeout=30000); g.wait_for_timeout(2500)
op(); fit=(z(),pos()); g.mouse.move(700,400); [(g.mouse.wheel(0,-100),g.wait_for_timeout(80)) for _ in range(4)]; g.mouse.down(button='middle'); g.mouse.move(760,450,steps=4); g.mouse.up(button='middle'); g.wait_for_timeout(600); a=(z(),pos()); print('fit',fit,'zoomed',a)
g.keyboard.press('f'); g.wait_for_timeout(900); print('next image same',(z(),pos())==a); op(); b=(z(),pos()); print('reopened same',b==a,b)
g.goto(B+'/tasks'); g.wait_for_timeout(1000); op(); print('after another page same',(z(),pos())==a)
g.click('.cvat-fit-control'); g.wait_for_timeout(600); print('fit button',(z(),pos())==fit); op(); print('reopened after fit',(z(),pos())==fit)
g.evaluate("localStorage.setItem('latestZoomStorage','{broken')"); op(); print('broken storage',(z(),pos())==fit); s.end()
