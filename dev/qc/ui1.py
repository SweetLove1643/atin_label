from ses import *
s=Ses(); js=[0,0]
def rs(r):
    if r.url.split('?')[0].endswith('.js'):
        try: js[0]+=len(r.body()); js[1]+=1
        except Exception: pass
s.g.on('response',rs)
g=s.go('/tasks',3000); print('first load JS MB',round(js[0]/1e6,2),'files',js[1])
for p in ['/','/projects','/projects/2','/projects/2#statistics','/tasks/4','/tasks/4#statistics','/jobs','/models','/requests','/import-from-cvat','/cloudstorages']:
    n=len(s.err); g=s.go(p,2300); print(p,len(g.inner_text('body')),s.err[n:]); s.shot('u'+p.replace('/','_').replace('#','-'))
g=s.go('/tasks/4/jobs/8',5000); s.shot('u_editor'); print('status bar:',g.inner_text('.cvat-annotation-status-bar').replace('\n',' | '))
s.end()
