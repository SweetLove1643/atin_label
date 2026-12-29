from ses import *
import sys
s=Ses(theme=sys.argv[1]); g=s.g
for p in ['/','/projects','/tasks','/jobs','/models','/requests','/cloudstorages','/import','/import-from-cvat','/users','/profile','/projects/2','/tasks/4','/tasks?filter=%7B%22and%22%3A%5B%7B%22%3D%3D%22%3A%5B%7B%22var%22%3A%22id%22%7D%2C1%5D%7D%5D%7D','/tasks/4/jobs/8']:
    n=len(s.err); s.go(p,2300); t=g.inner_text('body'); h=re.findall(r'[^\n]*(?:CVAT|[Oo]rganization|workspace)[^\n]*',t); links=g.evaluate("[...document.querySelectorAll('a[href]')].map(a=>a.href).filter(h=>/cvat|opencv/i.test(h))")
    print(p[:30],'|',g.url[len(B):][:40],'| text',h[:3],'| links',links[:3],'| err',s.err[n:][:3]); s.shot(f'v5_{sys.argv[1]}_'+re.sub(r'\W+','_',p)[:20])
s.end()
