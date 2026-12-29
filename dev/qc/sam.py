from ses import *
s=Ses(); s.c.request.get(B+'/api/users/self'); g=s.go('/tasks/1/jobs/2',4500); g.click('.cvat-tools-control'); g.wait_for_timeout(1200)
P='.ant-tabs-tabpane-active '
m=[x for x in g.query_selector_all(P+'.ant-select') if 'Select a model' in x.inner_text() and x.is_visible()]
if m: m[-1].click(); g.wait_for_timeout(500); g.click('.ant-select-dropdown:visible >> text=/SAM 2/',timeout=5000); g.wait_for_timeout(600)
g.click('.ant-tabs-tabpane-active .ant-switch >> nth=1'); g.wait_for_timeout(300); s.shot('sam0'); g.click('button:has-text("Add visual prompts")',timeout=5000); g.wait_for_timeout(600)
g.mouse.move(705,500,steps=4); g.mouse.click(705,500); g.wait_for_timeout(5000); s.shot('sam1'); g.keyboard.press('n'); g.wait_for_timeout(1500); s.shot('sam2'); print(g.inner_text('.cvat-annotation-status-bar').replace('\n',' | '))
s.end()
