# Changing the own password ends the other logins, this one stays. The password is put back. Also: the source link of About.
from ses import *
import secrets
e=env('D:/Project/ATIN/cvat/dev/agy/state/server-qc-user.sh'); u,old=e['CVAT_USERNAME'],e['CVAT_PASSWORD']; new='Qc-'+secrets.token_urlsafe(12)
a=Ses(u,old); g=a.go('/')
c2=a.b.new_context(); r=c2.request.post(B+'/api/auth/login',data={'username':u,'password':old}); tok=r.json().get('key')
me=lambda c,**k: c.request.get(B+'/api/users/self',**k).status
def change(frm,to):
    H={'X-CSRFToken':next(z['value'] for z in a.c.cookies() if 'csrf' in z['name']),'Origin':B,'Referer':B+'/'}
    return a.c.request.post(B+'/api/auth/password/change',headers=H,data={'old_password':frm,'new_password1':to,'new_password2':to}).status
print('before: this',me(a.c),'other',me(c2))
ok=False
try:
    ok=change(old,new)==200; print('changed',ok,'| this',me(a.c),'| other',me(c2),'| old token',a.p.request.new_context().get(B+'/api/users/self',headers={'Authorization':f'Token {tok}'}).status if tok else None)
finally: print('put back',change(new,old) if ok else 'not needed', 'login with old password',a.b.new_context().request.post(B+'/api/auth/login',data={'username':u,'password':old}).status)
g=a.go('/'); g.click('.cvat-header-menu-user-dropdown'); g.wait_for_timeout(500); g.get_by_text('About',exact=True).first.click(timeout=5000); g.wait_for_timeout(700); print('About link',g.get_attribute('.cvat-about-source-code-link','href')); a.end()
