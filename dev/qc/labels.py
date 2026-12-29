from ses import *
s=Ses(); r=s.c.request; g=s.g; P=5
L=lambda: {x['name']:(x['id'],x['type'],len(x['attributes']),len(x.get('sublabels') or [])) for x in r.get(f'{B}/api/labels?project_id={P}&page_size=100').json()['results']}
s.go(f'/projects/{P}',3500); rows=lambda: g.query_selector_all('.cvat-labels-editor-row'); row=lambda n:[x for x in rows() if x.query_selector('.cvat-label-name-input') and x.query_selector('.cvat-label-name-input').input_value()==n][0]
i=row('sk').query_selector('.cvat-label-name-input'); i.fill('sk2'); i.press('Enter'); g.wait_for_timeout(2000); print('rename skeleton',L())
i=row('box').query_selector('.cvat-label-name-input'); i.fill('m'); i.press('Enter'); g.wait_for_timeout(1500); print('rename to duplicate',L().keys(), [e.inner_text() for e in g.query_selector_all('.cvat-labels-editor-inline-error')]); 
s.go(f'/projects/{P}',3000); row('m').query_selector('.cvat-labels-editor-attributes-toggle').click(); g.wait_for_timeout(600); s.shot('v3a')
s.go(f'/projects/{P}',3000); row('added').query_selector('.cvat-labels-editor-delete-button').click(); g.wait_for_timeout(700); m=g.query_selector('.ant-modal-confirm'); print('confirm',m and m.inner_text()[:150].replace('\n',' | ')); s.shot('v3b')
if m: g.click('.ant-modal-confirm-btns button:last-child'); g.wait_for_timeout(2000)
print('after delete',L())
g.click('.cvat-labels-editor-more-button'); g.wait_for_timeout(500); print('more',g.inner_text('.ant-dropdown-menu')); g.click('.ant-dropdown-menu li:last-child'); g.wait_for_timeout(1200); s.shot('v3c'); s.end()
