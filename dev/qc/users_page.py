from ses import *
s=Ses('v12admin','Local-only-9x'); s.g.set_default_timeout(6000); r=s.c.request; g=s.g; api=lambda: {u['username']:u for u in r.get(B+'/api/users?page_size=100').json()['results']}
s.go('/users',2500); row=lambda n: g.locator('tr',has_text=n).first
g.click('button:has-text("Create user")'); g.wait_for_timeout(700); d=g.locator('.ant-modal').last; print('fields',[(i.get_attribute('id'),i.get_attribute('type')) for i in d.locator('input').all()]); s.shot('us2')
d.locator('input[id$=username]').fill('v12new'); d.locator('input[id$=email]').fill('v12new@example.com')
b=d.locator('button:has-text("Generate")'); print('generate in create',b.count()); 
pw=d.locator('.ant-input-password input').first
if b.count(): b.click(); g.wait_for_timeout(300); 
if not pw.input_value(): pw.fill('Fresh-local-7k')
P=pw.input_value(); print('len',len(P)); d.locator('.ant-modal-footer button').last.click(); g.wait_for_timeout(2000); s.shot('us3'); print('dialogs',[m.inner_text()[:200].replace('\n',' | ') for m in g.locator('.ant-modal:visible').all()])
u=api().get('v12new'); print('created',u and (u['groups'],u['is_active'],u['email'])); g.keyboard.press('Escape'); g.wait_for_timeout(500)
n=s.b.new_context(); L=lambda p: n.request.post(B+'/api/auth/login',data={'username':'v12new','password':p}).status; print('new user login',L(P))
s.go('/users',2500); row('v12new').locator('button[aria-label=Lock]').click(); g.wait_for_timeout(900); [x.click() for x in g.locator('.ant-modal-confirm-btns button:last-child, .ant-popconfirm-buttons button:last-child').all()]; g.wait_for_timeout(1500); print('locked',api()['v12new']['is_active'],'login',s.b.new_context().request.post(B+'/api/auth/login',data={'username':'v12new','password':P}).status)
s.go('/users',2500); row('v12new').locator('button[aria-label="Set password"]').click(); g.wait_for_timeout(600); d=g.locator('.ant-modal').last; d.locator('button:has-text("Generate")').click(); g.wait_for_timeout(300); s.shot('us4'); d.locator('.ant-modal-footer button').last.click(); g.wait_for_timeout(1500); s.shot('us5'); print('after set',g.locator('.ant-modal').last.inner_text()[:200].replace('\n',' | ')); g.keyboard.press('Escape')
s.go('/users',2500); row('v12new').locator('button[aria-label=Delete]').click(); g.wait_for_timeout(700); print('confirm',g.locator('.ant-modal-confirm, .ant-popconfirm').last.inner_text()[:220].replace('\n',' | ')); g.locator('.ant-modal-confirm-btns button, .ant-popconfirm-buttons button').last.click(); g.wait_for_timeout(1500); print('deleted','v12new' not in api())
me=row('v12admin'); print('own row disabled',[(b.get_attribute('aria-label'),b.is_disabled()) for b in me.locator('button').all()])
s.end()
