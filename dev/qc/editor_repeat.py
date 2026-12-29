import os,sys,time,ctypes
class M(ctypes.Structure): _fields_=[("l",ctypes.c_ulong),("load",ctypes.c_ulong)]+[(k,ctypes.c_ulonglong) for k in("tp","ap","tpf","apf","tv","av","ae")]
def free():
    m=M(); m.l=ctypes.sizeof(M); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return f"ram {m.ap>>20}MB commit {m.apf>>20}MB"
from playwright.sync_api import sync_playwright
U="http://127.0.0.1:8088"; n=int(sys.argv[1]); theme=sys.argv[2]
with sync_playwright() as p:
    b=p.chromium.launch(channel="chrome",headless=True); c=b.new_context(viewport={"width":1366,"height":768},color_scheme=theme); pg=c.new_page()
    pg.goto(U+"/auth/login"); pg.fill("input[id*=credential]",os.environ["CVAT_USERNAME"]); pg.fill("input[type=password]",os.environ["CVAT_PASSWORD"]); pg.click("button[type=submit]"); pg.wait_for_selector(".cvat-right-header")
    ev=[]; t0=[0]
    lg=lambda k,s: ev.append(f"{time.perf_counter()-t0[0]:6.2f} {k} {s[:170]}")
    pg.on("request",lambda r:"/api/" in r.url and lg(">",r.method+" "+r.url.replace(U,"")))
    pg.on("requestfinished",lambda r:"/api/" in r.url and lg("<",r.url.replace(U,"")))
    pg.on("requestfailed",lambda r:lg("X",r.url.replace(U,"")+" "+str(r.failure)))
    pg.on("console",lambda m:m.type in("error","warning") and lg("C",m.text)); pg.on("pageerror",lambda e:lg("E",str(e)))
    jobs=[(1,1),(2,2),(3,3),(4,7)]
    stuck=0
    for i in range(n):
        for t,j in jobs:
            for path,sel in ((f"/tasks/{t}",".cvat-task-details"),(f"/tasks/{t}/jobs/{j}","#cvat_canvas_background")):
                ev.clear(); t0[0]=time.perf_counter(); pg.goto(U+path)
                try: pg.wait_for_selector(sel,timeout=15000); print(i,path,f"ok {time.perf_counter()-t0[0]:.1f}",free(),flush=True)
                except Exception:
                    stuck+=1; print(i,path,"STUCK",free())
                    t1=time.perf_counter()
                    try: pg.set_default_timeout(8000); print("  js alive:",pg.evaluate("[document.readyState,performance.now()|0,document.body.className]"),f"{time.perf_counter()-t1:.2f}s")
                    except Exception as e: print("  js dead:",str(e)[:100])
                    pg.screenshot(path=sys.argv[3]+f"/stuck{stuck}.png"); print("\n".join(ev)); print(pg.inner_text("body")[:300].replace("\n"," | "),flush=True)
                    if stuck>2: sys.exit()
                pg.wait_for_timeout(100 if i%2 else 1500)
    b.close()
