import requests,glob,time,os,sys
from urllib.parse import quote
B='http://127.0.0.1:8089/api'; D='D:/Project/ATIN/cvat/dev/bench/data'
s=requests.Session(); s.auth=('olduser','old-local-only')
def j(m,p,**k):
    r=s.request(m,B+p,**k); assert r.ok,(p,r.status_code,r.text[:400]); return r.json() if r.content else None
def data(t,files,**f):
    rq=j('POST',f'/tasks/{t}/data',data={'image_quality':70,'use_cache':'true',**f},files=[(f'client_files[{i}]',(os.path.basename(x),open(x,'rb'))) for i,x in enumerate(files)])['rq_id']
    while (q:=j('GET','/requests/'+quote(rq,safe='')))['status'] not in('finished','failed'): time.sleep(1)
    print(t,q['status'],q.get('message'),j('GET',f'/tasks/{t}')['size'])
L=[{'name':'person','color':'#ff0000','attributes':[{'name':'age','mutable':False,'input_type':'select','values':['adult','child'],'default_value':'adult'}]},{'name':'xe máy','color':'#00ff00','attributes':[]},
 {'name':'pose','type':'skeleton','attributes':[],'sublabels':[{'name':'1','type':'points','attributes':[]},{'name':'2','type':'points','attributes':[]}],'svg':'<line x1="20" y1="20" x2="60" y2="60" data-type="edge" data-node-from="1" data-node-to="2"></line><circle r="1" cx="20" cy="20" data-type="element node" data-element-id="1" data-node-id="1" data-label-name="1"></circle><circle r="1" cx="60" cy="60" data-type="element node" data-element-id="2" data-node-id="2" data-label-name="2"></circle>'}]
p=j('POST','/projects',json={'name':'QC Dự án cũ','labels':L})['id']
lab={x['name']:x for x in j('GET',f'/labels?project_id={p}')['results']}; P,X,K=lab['person'],lab['xe máy'],lab['pose']; age=P['attributes'][0]['id']
imgs=sorted(glob.glob(D+'/T1/*.jpg'))[:12]; vid=glob.glob(D+'/T2/*.mp4')[0]
b=dict(occluded=False,group=0,source='manual',attributes=[])
t1=j('POST','/tasks',json={'name':'QC ảnh','project_id':p,'segment_size':5,'consensus_replicas':int(sys.argv[1]) if len(sys.argv)>1 else 0})['id']; data(t1,imgs)
sh=[{**b,'type':'rectangle','frame':f,'label_id':P['id'],'points':[100+f,100,300,400],'attributes':[{'spec_id':age,'value':'child'}],'source':'auto' if f%2 else 'manual'} for f in range(12)]
sh+=[{**b,'type':'polygon','frame':2,'label_id':X['id'],'points':[10,10,200,10,200,200,20,220]},{**b,'type':'mask','frame':3,'label_id':X['id'],'points':[0,4,2,4,6,0,50,60,53,63]}]
e=[{**b,'type':'points','frame':4,'label_id':q['id'],'points':[200+i*50,200+i*50],'outside':False} for i,q in enumerate(K['sublabels'])]
sh+=[{**b,'type':'skeleton','frame':4,'label_id':K['id'],'points':[],'elements':e}]
j('PUT',f'/tasks/{t1}/annotations',json={'version':0,'shapes':sh,'tracks':[],'tags':[{'frame':1,'label_id':P['id'],'group':0,'source':'manual','attributes':[{'spec_id':age,'value':'adult'}]}]})
t2=j('POST','/tasks',json={'name':'QC video','project_id':p})['id']; data(t2,[vid],frame_filter='step=5')
n=j('GET',f'/tasks/{t2}')['size']
j('PUT',f'/tasks/{t2}/annotations',json={'version':0,'shapes':[],'tags':[],'tracks':[{'frame':0,'label_id':X['id'],'group':0,'source':'manual','attributes':[],'shapes':[{'type':'rectangle','frame':0,'points':[10,10,90,90],'occluded':False,'outside':False,'attributes':[]},{'type':'rectangle','frame':n-2,'points':[300,300,400,400],'occluded':True,'outside':False,'attributes':[]},{'type':'rectangle','frame':n-1,'points':[300,300,400,400],'occluded':False,'outside':True,'attributes':[]}]}]})
t3=j('POST','/tasks',json={'name':'QC task lẻ','labels':[{'name':'a','attributes':[]}]})['id']; data(t3,imgs[:3])
l3=j('GET',f'/labels?task_id={t3}')['results'][0]['id']; j('PUT',f'/tasks/{t3}/annotations',json={'version':0,'tags':[],'tracks':[],'shapes':[{**b,'type':'rectangle','frame':1,'label_id':l3,'points':[1,1,50,50]}]})
print('seeded',p,t1,t2,t3)
