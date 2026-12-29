from ses import *
s=Ses(); r=s.c.request; cnt=lambda t: len(r.get(f'{B}/api/tasks/{t}/annotations').json()['shapes'])
b={t:cnt(t) for t in (1,4,6)}; print('before',b)
g=s.go('/tasks',3000)
for t in (1,4,6):
    c=g.query_selector(f'.cvat-tasks-list-item:has(a[href="/tasks/{t}"]), .cvat-tasks-list-item:has-text("#{t}:")'); c.click(modifiers=['Control'],position={'x':300,'y':15}); g.wait_for_timeout(200)
s.shot('b0'); print('selected',len(g.query_selector_all('.cvat-item-selected')))
c.query_selector('.cvat-task-item-actions-button, .cvat-item-open-task-actions, button:has-text("Actions"), .cvat-actions-menu-button').click() if c.query_selector('.cvat-task-item-actions-button, .cvat-item-open-task-actions, button:has-text("Actions"), .cvat-actions-menu-button') else c.query_selector('text=Actions').click()
g.wait_for_timeout(700); s.shot('b1'); print(g.inner_text('.ant-dropdown:visible')[:400].replace('\n',' | '))

g.click('.ant-dropdown:visible >> text=/Automatic annotation \\(3\\)/'); g.wait_for_timeout(3000); s.shot('b2'); D='.cvat-batch-runner-dialog '; print('DIALOG',g.inner_text(D)[:700].replace('\n',' | '))

g.locator(D+'.cvat-batch-runner-group').nth(2).locator('input[type=checkbox]').first.click()
while True:
    m=[x for x in g.query_selector_all(D+'.ant-select') if x.is_visible() and 'Select a model' in x.inner_text()]
    if not m: break
    m[0].scroll_into_view_if_needed(); m[0].click(); g.wait_for_timeout(500); g.locator('.ant-select-dropdown:visible >> text="QC person"').last.click(timeout=5000); g.wait_for_timeout(700)
g.click('.cvat-batch-runner-run-button',timeout=5000); g.wait_for_timeout(12000); s.shot('b3'); print('RUNS',g.inner_text(D)[:500].replace('\n',' | ')); print('after run',{t:cnt(t) for t in (1,4,6)})
g=s.go('/tasks/1',2500); g.click('button:has-text("Actions")'); g.wait_for_timeout(500); g.click('.ant-dropdown:visible >> text="Undo automatic annotation"'); g.wait_for_timeout(2000); s.shot('b4'); print('UNDO',g.inner_text('.cvat-autolabel-runs-modal')[:400].replace('\n',' | '))
g.click('.cvat-autolabel-runs-restore-button >> nth=0'); g.wait_for_timeout(1000); s.shot('b5'); g.locator('.ant-modal-confirm:visible button.ant-btn-primary, .ant-popconfirm:visible button.ant-btn-primary').last.click(timeout=5000); g.wait_for_timeout(2500); print('after undo of task 1',{t:cnt(t) for t in (1,4,6)}); s.end()
