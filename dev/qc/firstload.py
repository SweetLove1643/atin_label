# JavaScript that the browser loads for the login page and for the first page after login, in MB before compression.
from ses import *
s=Ses(); g=s.g; seen=[]
g.on('response',lambda r: seen.append(r) if r.request.resource_type=='script' else None)
for p in sys.argv[1:] or ['/','/tasks','/jobs']:
    seen.clear(); g.goto('about:blank'); g.goto(B+p); g.wait_for_timeout(5000)
    L=sorted(((len(r.body()),r.url.split('/')[-1]) for r in seen),reverse=True)
    print(p,f'{sum(a for a,_ in L)/1e6:.2f} MB in {len(L)} files'); [print(f'   {a/1e3:8.0f} KB {n}') for a,n in L[:12]]
s.end()
