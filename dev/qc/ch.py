exec(open('k8.py').read().split('s=ses()')[0]); s=ses()
for i in (0,1,2,0,1):
    t=time.time(); r=s.get(B+f'/jobs/6/data?type=chunk&index={i}&quality=compressed',stream=True); a=time.time()-t; n=sum(len(c) for c in r.iter_content(65536)); b=time.time()-t; print(i,f'first byte {a*1000:.0f} ms, total {b*1000:.0f} ms, {n/1e6:.1f} MB, {n*8/1e6/(b-a):.0f} Mbit/s')
