import os,sys
from playwright.sync_api import sync_playwright
U="http://127.0.0.1:8088"; out=sys.argv[1]
JS='''()=>{const lum=c=>{const m=c.match(/[\\d.]+/g);if(!m)return null;const a=m.length>3?+m[3]:1;return [0.2126*m[0]+0.7152*m[1]+0.0722*m[2],a]};
const bg=e=>{while(e){const b=lum(getComputedStyle(e).backgroundColor);if(b&&b[1]>0.5)return b[0];e=e.parentElement}return 255};
const r={};for(const e of document.querySelectorAll('svg path,svg rect,svg circle,svg polygon,svg g,span,button,a,div,p,td')){const b=e.getBoundingClientRect();if(!b.width||b.y>innerHeight)continue;
const svg=e.closest('svg');if(svg&&svg.closest('#cvat_canvas_wrapper'))continue;const st=getComputedStyle(e);let c;if(svg){if(e.tagName=='g')continue;c=st.fill=='none'?st.stroke:st.fill}else{if(![...e.childNodes].some(n=>n.nodeType==3&&n.textContent.trim()))continue;c=st.color}
const l=lum(c);if(!l||l[1]<0.3)continue;const d=Math.abs(l[0]-bg(e.parentElement));const d2=svg?d:Math.abs(l[0]-bg(e));if(d2<50){let h=e.closest('[class*=cvat]');const k=(svg?'svg ':'txt ')+(h?String(h.className.baseVal??h.className).split(' ').filter(x=>x.includes('cvat')).slice(0,2).join('.'):'?')+' '+c+' attr='+(e.getAttribute('fill')||'')+' "'+(svg?'':e.textContent.trim().slice(0,20))+'"';r[k]=(r[k]||0)+1}}return r}'''
with sync_playwright() as p:
    b=p.chromium.launch(channel="chrome",headless=True); c=b.new_context(viewport={"width":1366,"height":768},color_scheme=sys.argv[2] if len(sys.argv)>2 else "dark"); pg=c.new_page(); pg.set_default_timeout(40000)
    pg.goto(U+"/auth/password/reset/confirm?uid=x&token=y"); pg.wait_for_timeout(4000); print("reset link stays at:",pg.url.replace(U,"")); pg.screenshot(path=out+"/d-reset.png")
    pg.goto(U+"/auth/login"); pg.fill("input[id*=credential]",os.environ["CVAT_USERNAME"]); pg.fill("input[type=password]",os.environ["CVAT_PASSWORD"]); pg.click("button[type=submit]"); pg.wait_for_selector(".cvat-right-header")
    for name,path,sel in [("home","/",".cvat-my-work-page"),("tasks","/tasks",".cvat-tasks-list-item"),("task","/tasks/1",".cvat-task-details"),("jobs","/jobs",".cvat-jobs-page"),("create","/tasks/create",".cvat-create-task-content"),("projcreate","/projects/create","input"),("storage","/cloudstorages/create","input"),("editor","/tasks/3/jobs/3","#cvat_canvas_background")]:
        pg.goto(U+path); pg.wait_for_selector(sel); pg.wait_for_timeout(4000 if name=="editor" else 1500); print("==",name)
        for k,v in list(pg.evaluate(JS).items())[:25]: print("  ",v,k)
        pg.screenshot(path=f"{out}/d-{name}.png")
    b.close()
