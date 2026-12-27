from ses import *
s=Ses(); g=s.go('/models',3000); N='qc2_model_yolo26_people'
def menu(item):
    g.click(f'[aria-label="Actions for {N}"]'); g.wait_for_timeout(500); g.click(f'.ant-dropdown:visible >> text="{item}"'); g.wait_for_timeout(1500)
def card(): return g.inner_text(f'.ant-card:has-text("{N}")').replace('\n',' | ')
def note(): return [x.inner_text().replace('\n',' ')[:160] for x in g.query_selector_all('.ant-notification-notice, .ant-message-notice')]
print('start',card())
for a in ('Unload from VRAM','Load into VRAM'):
    try: menu(a); g.wait_for_timeout(5000); print(a,card(),note())
    except Exception as e: print(a,'-',str(e)[:80]); g.keyboard.press('Escape'); g.wait_for_timeout(500)
menu('Disable'); print('Disable',card(),note())
print('functions',[f['id'] for f in s.c.request.get(B+'/api/lambda/functions').json()])
menu('Enable'); print('Enable',card())
menu('Edit'); print('EDIT',g.inner_text('.ant-modal:visible')[:300]); s.shot('m5edit'); g.keyboard.press('Escape'); g.wait_for_timeout(700)
menu('Replace weights'); g.set_input_files('.ant-modal:visible input[type=file]','e2e/person.pt'); g.wait_for_timeout(7000); s.shot('m5rep'); print('REP',g.inner_text('.ant-modal:visible')[:500]); 
b=g.query_selector_all('.ant-modal:visible button.ant-btn-primary'); print([x.inner_text() for x in b]); b[-1].click(); g.wait_for_timeout(4000); s.shot('m5rep2'); print(note(),g.inner_text('body')[-300:] if not g.query_selector('.ant-modal:visible') else g.inner_text('.ant-modal:visible')[:300]); g.keyboard.press('Escape'); g.wait_for_timeout(700)
menu('Versions & rollback'); g.wait_for_timeout(1500); s.shot('m5ver'); print('VER',g.inner_text('.ant-modal:visible, .ant-drawer:visible')[:600]); s.end()
