import json,subprocess,statistics,datetime,time
TZ=datetime.timezone(datetime.timedelta(hours=8))
import sys; sys.path.insert(0,"/workspace/tools"); from scan12 import CN_PEERS as P
now=datetime.datetime.now(TZ); out=[]
for h in P:
    rows=[];cur=None
    for pg in range(3):
        u=f'https://api.fxtwitter.com/2/profile/{h}/statuses?count=100'+(f'&cursor={cur}' if cur else '')
        r=subprocess.run(['curl','-s','-m','25','-A','hark-agent/1.0',u],capture_output=True,text=True).stdout
        try: j=json.loads(r)
        except: time.sleep(3); continue
        rs=j.get('results') or []
        for t in rs:
            if t.get('replying_to') or t.get('reposted_by'): continue
            rows.append((datetime.datetime.fromtimestamp(t['created_timestamp'],TZ),t.get('views') or 0,t['text'].replace('\n',' / ')[:90],t['url'],t['id']))
        cur=(j.get('cursor') or {}).get('bottom')
        if not rs or not cur or min(x[0] for x in rows or [(now,)])<now-datetime.timedelta(days=14): break
        time.sleep(1.5)
    d={x[4]:x for x in rows}; rows=list(d.values())
    vs=[v for ts,v,*_ in rows if (now-ts).days<14 and v]
    med=statistics.median(vs) if vs else 0
    today=[x for x in rows if x[0].date()==now.date()]
    print(f'## {h} med={med:.0f} n14={len(vs)} today={len(today)}',flush=True)
    for ts,v,tx,u,_ in sorted(today,key=lambda r:-r[1])[:3]:
        print(f'  {ts:%H:%M} {v} x{(v/med if med else 0):.1f} {tx} {u}',flush=True)
    time.sleep(1.5)
