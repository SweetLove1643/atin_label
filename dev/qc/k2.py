import os; SERVER=os.environ.get("ATINLABEL_URL","http://localhost:8088")
import sys,threading,random,collections,time
sys.argv=['x']; src=open('back.py').read().split("A={}")[0]; exec(src)
new=C(SERVER,e['CVAT_USERNAME'],e['CVAT_PASSWORD'])
ts={t['name']:t['id'] for t in new.j('GET','/tasks?project_id=2').json()['results']}; print(ts)
def cnt(t): 
    a=new.j('GET',f'/tasks/{t}/annotations').json(); return dict(collections.Counter(x['type'] for x in a['shapes'])),len(a['tags']),len(a['tracks'])
t0=ts['QC ảnh']
for fm in ('COCO 1.0','Ultralytics YOLO Detection 1.0','CVAT 1.1'):
    q=new.wait(new.j('POST',f'/tasks/{t0}/dataset/export',params={'format':fm+('' if fm!='CVAT 1.1' else ''),'save_images':'false'} if fm!='CVAT 1.1' else {'format':'CVAT for images 1.1','save_images':'false'}).json()['rq_id'])
    f='ds.zip'; open(f,'wb').write(new.j('GET',new.b+q['result_url'].split('/api',1)[1]).content)
    # empty copy of the task
    if fm=='COCO 1.0':
        new.export('tasks',t0,'t0.zip'); 
        new_id=new.restore('tasks','t0.zip')
    new.s.delete(f"{new.b}/tasks/{new_id}/annotations").raise_for_status(); before=cnt(new_id)
    r=new.j('POST',f'/tasks/{new_id}/annotations',params={'format':fm if fm!='CVAT 1.1' else 'CVAT 1.1'},files={'annotation_file':open(f,'rb')}); q=new.wait(r.json()['rq_id'])
    print(fm,q['status'],(q.get('message') or '')[-200:],'| source',cnt(t0),'| empty',before,'| imported',cnt(new_id))
# K8: three people work on different jobs at the same time
js=[x for x in new.j('GET',f'/jobs?task_id={new_id}&page_size=50').json()['results'] if x['type']=='annotation'][:3]; print([(x['id'],x['start_frame'],x['stop_frame']) for x in js])
new.s.delete(f"{new.b}/tasks/{new_id}/annotations"); lab=[l for l in new.j('GET',f'/labels?task_id={new_id}').json()['results'] if l['name']=='person'][0]['id']
errs=[];lat=[]
def work(k,x):
    c=C(SERVER,e['CVAT_USERNAME'],e['CVAT_PASSWORD'])
    for i in range(25):
        t=time.time()
        try: c.j('PATCH',f"/jobs/{x['id']}/annotations?action=create",json={'version':0,'tags':[],'tracks':[],'shapes':[{'type':'rectangle','frame':x['start_frame'],'label_id':lab,'points':[k,i,k+10,i+10],'occluded':False,'group':0,'source':'manual','attributes':[]}]}); c.j('GET',f"/jobs/{x['id']}/data?type=chunk&index=0&quality=compressed")
        except Exception as ex: errs.append(str(ex)[:150])
        lat.append(time.time()-t)
T=[threading.Thread(target=work,args=(k,x)) for k,x in enumerate(js)]; [t.start() for t in T]; [t.join() for t in T]
for k,x in enumerate(js):
    a=new.j('GET',f"/jobs/{x['id']}/annotations").json()['shapes']; print('job',x['id'],len(a),'all own',all(s['points'][0]==k for s in a),len({s['points'][1] for s in a}))
print('errors',errs[:3],'median',round(sorted(lat)[len(lat)//2],3),'max',round(max(lat),3)); new.s.delete(f"{new.b}/tasks/{new_id}")
