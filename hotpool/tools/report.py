#!/usr/bin/env python3
"""试跑汇报: 把候选池里还没报过的条目, 追加成当天 issue 的一条评论 (北京时间按天开一个 issue)."""
import json, os, re, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules

# 2026-12-15 对标 feishu: 能写成「现在就能薅 / 现在就要避」的实操条目打标
PRACTICAL = re.compile(r'(?i)额度|限额|不扣|白嫖|免费|羊毛|漏洞|bug|检测|风控|封号|降智|重置|reset|rate[\s-]*limit|quota|usage\s+limit|free\b|exploit|workaround|loophole|banned|suspended')
KIND = {'news': '📰 新闻/热帖', 'story': '🧑 真人故事', 'meme': '😂 段子/梗图/视频'}


def gh(method, path, data=None):
    req = urllib.request.Request('https://api.github.com' + path, method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'],
                                          'Accept': 'application/vnd.github+json'})
    return json.load(urllib.request.urlopen(req, timeout=30))


def main():
    pb = hardrules.playbook_dir()
    pool = pb / 'state' / 'topic_pool.jsonl'
    done_p = pb / 'state' / 'reported.txt'
    done = set(done_p.read_text().split()) if done_p.exists() else set()
    rows = []
    if pool.exists():
        for l in pool.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(l)
            except Exception:
                continue
            if r.get('id') and r['id'] not in done:
                rows.append(r)
    if not rows:
        print('没有新条目'); return 0
    bj = time.strftime('%H:%M', time.gmtime(time.time() + 8 * 3600))
    day = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 8 * 3600))
    out = [f'### {bj} 这一轮新进 {len(rows)} 条']
    for k in ('news', 'story', 'meme'):
        sub = sorted([r for r in rows if r.get('kind') == k], key=lambda r: -float(r.get('score') or 0))
        if not sub:
            continue
        out.append(f'\n**{KIND[k]}（{len(sub)}）**')
        for i, r in enumerate(sub, 1):
            t = ' '.join((r.get('title') or '').split())[:140]
            tags = ''
            if r.get('sub') == '[英文长文]':
                tags += '📖英文长文 '
            if PRACTICAL.search(f"{t} {r.get('source_text','')}"):
                tags += '🛠️实操 '
            out.append(f"{i}. {tags}{r.get('author','')} {t}\n   {r.get('url','')}")
    body = '\n'.join(out)
    repo, token = os.environ.get('GITHUB_REPOSITORY'), os.environ.get('GITHUB_TOKEN')
    if not repo or not token:
        print(body)
    else:
        title = f'🧪 热点池试跑 {day}'
        num = None
        for it in gh('GET', f'/repos/{repo}/issues?state=open&labels=hotpool&per_page=20'):
            if it['title'] == title:
                num = it['number']
        if num is None:
            try:
                gh('POST', f'/repos/{repo}/labels', {'name': 'hotpool', 'color': 'f9a825'})
            except Exception:
                pass
            num = gh('POST', f'/repos/{repo}/issues', {'title': title, 'labels': ['hotpool'],
                     'body': '照 Hark-X 的抓法并行试跑：X 名单热帖、OpenRouter/官方故障/论坛、Reddit、V2EX。每 30 分钟一轮，有新条目就在下面追加一条评论。'})['number']
        gh('POST', f'/repos/{repo}/issues/{num}/comments', {'body': body})
        print('已追加到 issue #', num)
    done |= {r['id'] for r in rows}
    done_p.write_text('\n'.join(sorted(done)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
