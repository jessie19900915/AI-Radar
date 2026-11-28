#!/usr/bin/env python3
# 拉 @VeknQAQ 主帖+回复, 按北京时间日期汇总 (打工实录用)。用法: own_posts.py 2026-11-10 2026-11-17
import sys, json, subprocess, datetime, statistics, time
CST=datetime.timezone(datetime.timedelta(hours=8))
d0=datetime.date.fromisoformat(sys.argv[1]); d1=datetime.date.fromisoformat(sys.argv[2])
posts=[]; cursor=None
for page in range(40):
    url='https://api.fxtwitter.com/2/profile/VeknQAQ/statuses?count=100'+(f'&cursor={cursor}' if cursor else '')
    raw=subprocess.run(['curl','-s','-m','30','-A','hark-agent/1.0',url],capture_output=True,text=True).stdout
    try: j=json.loads(raw)
    except Exception: time.sleep(5); continue
    rs=j.get('results') or []
    if not rs: break
    for s in rs:
        t=datetime.datetime.fromtimestamp(s.get('created_timestamp',0),CST)
        posts.append((t,s))
    oldest=min(p[0] for p in posts).date()
    cursor=(j.get('cursor') or {}).get('bottom')
    if oldest<d0 or not cursor: break
    time.sleep(2)
seen=set(); out={}
for t,s in posts:
    if s['id'] in seen: continue
    seen.add(s['id']); d=t.date()
    if not (d0<=d<=d1): continue
    if (s.get('author') or {}).get('screen_name','').lower()!='veknqaq': continue
    o=out.setdefault(str(d),{'main':[],'reply':0})
    if s.get('replying_to') or s.get('replying_to_status'): o['reply']+=1
    else: o['main'].append(s.get('views') or 0)
for d in sorted(out):
    v=out[d]['main']
    print(json.dumps({'date':d,'posts':len(v),'replies':out[d]['reply'],'max':max(v) if v else 0,'median':statistics.median(v) if v else 0,'gt500':sum(x>=500 for x in v),'gt1000':sum(x>=1000 for x in v)}))
print('TOTAL_FETCHED',len(seen))
