from ses import *
s=Ses(); r=s.c.request
for k,i in (('tasks',4),('jobs',8),('projects',2)):
    x=r.get(f'{B}/api/{k}/{i}/statistics').json(); print(k,i,str(x)[:260])
a=r.get(B+'/api/tasks/4/annotations').json(); import collections; print('real shapes',dict(collections.Counter(x['type'] for x in a['shapes'])),'tags',len(a['tags']),'frames',len({x['frame'] for x in a['shapes']+a['tags']}))
g=s.go('/tasks/4',2500); g.click('.cvat-task-page-tabs .ant-tabs-tab:has-text("Statistics")'); g.wait_for_timeout(2000); s.shot('st1'); print([c.inner_text().replace('\n',' ') for c in g.query_selector_all('.cvat-statistics-card')])
with g.expect_download(timeout=5000) as d: g.click('.cvat-statistics-download-csv >> nth=0')
print('csv',open(d.value.path(),encoding='utf-8-sig').read()[:200].replace('\n',' / '))
g=s.go('/tasks/4/jobs/8',4500); g.click('.cvat-annotation-header-info-button'); g.wait_for_timeout(2000); s.shot('st2'); s.end()
