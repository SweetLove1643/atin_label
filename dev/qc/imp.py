from ses import *
s=Ses(); g=s.go('/import-from-cvat',3000)
g.set_input_files('input[type=file]',['fromnew_t.zip','hỏng.zip','fromnew.zip'])
for i in range(110):
    g.wait_for_timeout(1500); t=g.inner_text('body')
    if not any(x in t for x in ('\nQueued\n','\nUploading\n','\nImporting\n','\nInspecting\n')): break
s.shot('imp'); print(i,t[t.find('Import from CVAT'):][:1500]); s.end()
