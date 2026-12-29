from ses import *
s=Ses('v12admin','Local-only-9x'); r=s.c.request; g=s.g; api=lambda: {u['username']:u for u in r.get(B+'/api/users?page_size=100').json()['results']}
H=lambda c=s.c:{'X-CSRFToken':next(k['value'] for k in c.cookies() if 'csrf' in k['name']),'Origin':B,'Referer':B+'/'}
print('API rights as a normal user:')
n=s.b.new_context(); q=n.request; print('login',q.post(B+'/api/auth/login',data={'username':'v12user','password':'Local-only-9x'}).status); U=api(); a=U['v12admin']['id']; u=U['v12user']['id']; h=H(n)
for m,p,d in (('post','/api/users',{'username':'x1','password':'Local-only-9x'}),('post',f'/api/users/{a}/password',{'password':'Hacked-9x-zz'}),('post',f'/api/users/{u}/password',{'password':'Hacked-9x-zz'}),('patch',f'/api/users/{u}',{'groups':['admin']}),('patch',f'/api/users/{u}',{'is_superuser':True}),('patch',f'/api/users/{a}',{'is_active':False}),('delete',f'/api/users/{a}',{})): print(' ',m,p,d.keys(),getattr(q,m)(B+p,data=d,headers=h).status)
print('  list sees',[x['username'] for x in q.get(B+'/api/users?page_size=100').json()['results']])
print('admin on self:',r.patch(f'{B}/api/users/{a}',data={'is_active':False},headers=H()).status,r.patch(f'{B}/api/users/{a}',data={'groups':['user']},headers=H()).status,r.delete(f'{B}/api/users/{a}',headers=H()).status)
print('admin sets password:',r.post(f'{B}/api/users/{u}/password',data={'password':'123'},headers=H()).status,r.post(f'{B}/api/users/{u}/password',data={'password':'Other-only-9x'},headers=H()).status,'old session now',q.get(B+'/api/users/self').status)
r.post(f'{B}/api/users/{u}/password',data={'password':'Local-only-9x'},headers=H())
print('sort',[(k,r.get(f'{B}/api/users?sort={k}').status) for k in ('username','-is_active','email','last_login','date_joined')])
s.go('/users',3000); s.shot('us1'); print('buttons',[ (b.inner_text(),b.get_attribute('aria-label')) for b in g.query_selector_all('.cvat-users-page button')][:12]); s.end()
