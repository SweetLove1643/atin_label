from ses import *
s=Ses(); M='.ant-modal:visible '
def opend():
    g=s.go('/tasks/4',4000); g.click('button:has-text("Actions")'); g.wait_for_timeout(600); g.click('text=Automatic annotation'); g.wait_for_timeout(2500); return g
g=opend(); g.query_selector_all(M+'.ant-select')[1].click(); g.wait_for_timeout(500); g.click('.ant-select-dropdown:visible >> text="QC person"'); g.wait_for_timeout(1200); s.shot('pre2'); print(g.inner_text(M)[:900])
g.click(M+'button:has-text("Save new")'); g.fill(M+'input[placeholder^="Preset name"]','Mặc định người'); g.click(M+'.cvat-project-presets-save-form button.ant-btn-primary'); g.wait_for_timeout(2000)
print(s.c.request.get(B+'/api/lambda/presets?project_id=2').json())
g=opend(); s.shot('pre3'); print('REOPEN',g.inner_text(M)[:500]); g.click(M+'button:has-text("Annotate")'); g.wait_for_timeout(9000); s.shot('pre4')
g=s.go('/projects/2',4000); s.shot('pre5'); print('PROJ',g.inner_text('body')[150:900].replace('\n',' | ')); s.end()
