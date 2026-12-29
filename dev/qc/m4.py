from ses import *
s=Ses(); g=s.go('/models',3000)
def menu(n,item):
    g.click(f'[aria-label="Actions for {n}"]'); g.wait_for_timeout(500); g.click(f'.ant-dropdown:visible >> text="{item}"'); g.wait_for_timeout(1200)
N='qc2_model_yolo26_people'
menu(N,'Test'); 
g.set_input_files('.ant-modal input[type=file]','e2e/006.jpg'); g.wait_for_timeout(1000); s.shot('m4a')
print([b.inner_text() for b in g.query_selector_all('.ant-modal button')])
for t in ('Run test','Run','Run inference','Predict'):
    q=g.query_selector(f'.ant-modal button:has-text("{t}")')
    if q: q.click(); break
g.wait_for_timeout(9000); s.shot('m4b'); print(g.inner_text('.ant-modal')[:700]); s.end()
