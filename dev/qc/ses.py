import os,re,sys
from playwright.sync_api import sync_playwright
B=os.environ.get('BASE','http://127.0.0.1:8099')
def env(p='D:/Project/ATIN/cvat/dev/agy/state/server-qc.sh'):
    return dict(l.strip().split('=',1) for l in open(p) if '=' in l)
class Ses:
    def __init__(s,user=None,pw=None,theme='light',w=1440,h=900):
        e=env(); s.p=sync_playwright().start(); s.b=s.p.chromium.launch(channel='chrome'); s.c=s.b.new_context(viewport={'width':w,'height':h},color_scheme=theme); s.g=s.c.new_page(); s.err=[]
        s.g.on('pageerror',lambda x:s.err.append('PAGE '+str(x)[:200])); s.g.on('response',lambda r:r.status>=400 and s.err.append(f'{r.status} {r.request.method} {r.url[-90:]}'))
        r=s.c.request.post(B+'/api/auth/login',data={'username':user or e['CVAT_USERNAME'],'password':pw or e['CVAT_PASSWORD']}); assert r.ok,r.text()
    def go(s,p,wait=2500): s.g.goto(B+p); s.g.wait_for_timeout(wait); return s.g
    def shot(s,n): s.g.screenshot(path=n+'.png')
    def end(s): print('ERRORS',s.err); s.b.close(); s.p.stop()
