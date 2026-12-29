from ses import *
s=Ses(); g=s.go('/models',3000); N='qc2_model_yolo26_people'
def menu(item):
    g.click(f'[aria-label="Actions for {N}"]'); g.wait_for_timeout(500); g.click(f'.ant-dropdown:visible >> text="{item}"'); g.wait_for_timeout(1500)
menu('Versions & rollback'); g.wait_for_timeout(1500); g.click('.ant-modal:visible button:has-text("Roll back to previous version")'); g.wait_for_timeout(1500); s.shot('m6a')
q=g.query_selector('.ant-popover:visible button.ant-btn-primary, .ant-modal-confirm:visible button.ant-btn-primary'); q and q.click(); g.wait_for_timeout(2500); print(g.inner_text('.ant-modal:visible')[:420]); s.go('/models',3000)
menu('Delete'); print('DEL',g.inner_text('.ant-modal:visible')); ok=g.query_selector('.ant-modal:visible button.ant-btn-primary, .ant-modal:visible button.ant-btn-dangerous'); print('enabled before typing',ok.is_enabled()); g.fill('.ant-modal:visible input[placeholder]',N); g.wait_for_timeout(300); print('after',ok.is_enabled()); s.shot('m6b'); ok.click(); g.wait_for_timeout(2500); print('left',[m['name'] for m in s.c.request.get(B+'/api/lambda/hub/models').json()['models']]); s.end()
e=env('D:/Project/ATIN/cvat/dev/agy/state/server-qc-user.sh'); s=Ses(e['CVAT_USERNAME'],e['CVAT_PASSWORD'],theme='dark'); g=s.go('/models',4000); s.shot('m6u'); print('USER',g.inner_text('body')[:500].replace('\n',' | ')); print([b.get_attribute('aria-label') or b.inner_text() for b in g.query_selector_all('button')]); s.end()
