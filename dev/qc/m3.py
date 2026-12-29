from ses import *
s=Ses(); g=s.go('/models',3000); M='.ant-modal-wrap:visible '
g.click('text=Add model'); g.set_input_files('.ant-modal input[type=file]','e2e/mô hình người.pt')
g.click('text=Continue to Save',timeout=60000); g.wait_for_timeout(700); s.shot('m3a')
for ph,v in (('e.g. atin','qc2'),('e.g. yolo26','yolo26'),('e.g. person_detection','people'),('Optional human-friendly name','Người (thử)')):
    g.fill(f'.ant-modal input[placeholder="{ph}"]',v)
g.wait_for_timeout(400); print([b.inner_text() for b in g.query_selector_all('.ant-modal button')]); s.shot('m3b')
g.query_selector_all('.ant-modal-content button.ant-btn-primary')[-1].click(); g.wait_for_timeout(3500); s.shot('m3c'); print(g.inner_text('body')[180:900])
g.click('[aria-label="Actions for qc2_model_yolo26_people"]') ; g.wait_for_timeout(600); s.shot('m3d'); print(g.inner_text('.ant-dropdown:visible')); s.end()
