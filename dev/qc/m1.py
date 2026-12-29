from ses import *
s=Ses(); g=s.go('/models',4000); s.shot('m1'); print(g.inner_text('body')[:1200]); print([b.inner_text() or b.get_attribute('aria-label') or b.get_attribute('class')[:60] for b in g.query_selector_all('button')]); s.end()
