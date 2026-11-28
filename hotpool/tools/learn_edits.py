#!/usr/bin/env python3
"""learn_edits.py (2026-11-25 18:12, 用户: 自我迭代, 多学 Gemini 改稿)

拉 @VeknQAQ 最近发出的推 (fxtwitter, 只读不登录), 和近 72h 交付稿逐条比对.
用户发出的版本和我交的稿有明显改动 (相似度 0.35~0.97) 就记一对到
state/edit_pairs.jsonl (按推文 id 去重), 供夜间复盘提炼成 edit_lessons.md.

用法:
  python3 learn_edits.py            # 抓取并记新对, 打印新对
  python3 learn_edits.py --dry-run  # 只打印不记
  python3 learn_edits.py --pending  # 列出还没提炼 (learned=false) 的对
  python3 learn_edits.py --learned <tweet_id> [...]  # 标记已提炼
  python3 learn_edits.py --traffic  # v3.12 流量复盘清单: 本号近 3 天全部主帖 (含原样发布) + 24h 同龄浏览 + 正向经验门槛
"""
import json, sys, time, difflib, re, urllib.request
from pathlib import Path
import hardrules

PB = hardrules.playbook_dir()
DELIV = PB / 'state' / 'deliveries.jsonl'
PAIRS = PB / 'state' / 'edit_pairs.jsonl'
LESSONS = PB / 'edit_lessons.md'
HANDLE = 'VeknQAQ'
LO, HI = 0.35, 0.97
WINDOW_H = 72


def _now_cst():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M')


def norm(s):
    s = re.sub(r'https?://\S+', '', s or '')
    return re.sub(r'\s+', '', s)


def sim(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def fetch_posts(n=20):
    url = f'https://api.fxtwitter.com/2/profile/{HANDLE}/statuses?count={n}'
    req = urllib.request.Request(url, headers={'User-Agent': 'hark-agent/1.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    out = []
    for it in data.get('results', []):
        if it.get('type') != 'status':
            continue
        out.append({'id': str(it.get('id')), 'url': it.get('url'), 'text': it.get('text', ''),
                    'created': it.get('created_at', '')})
    return out


def load_drafts(now=None):
    now = now or time.time()
    out = []
    if not DELIV.exists():
        return out
    for line in DELIV.read_text(encoding='utf-8').splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get('status') != 'delivered' or now - float(d.get('ts', 0)) > WINDOW_H * 3600:
            continue
        p = Path(d.get('path', ''))
        if not p.exists():
            continue
        out.append({'draft_id': d['draft_id'], 'mode': d.get('mode', ''), 'event': d.get('event', ''),
                    'text': p.read_text(encoding='utf-8').strip(), 'void': bool(d.get('t_void'))})
    return out


def match(posts, drafts):
    pairs = []
    for p in posts:
        best, bs = None, 0.0
        for d in drafts:
            s = sim(p['text'], d['text'])
            if s > bs:
                best, bs = d, s
        if best and LO <= bs < HI:
            pairs.append({'tweet_id': p['id'], 'tweet_url': p['url'], 'posted': p['text'],
                          'draft_id': best['draft_id'], 'mode': best['mode'], 'event': best['event'],
                          'draft': best['text'], 'sim': round(bs, 3), 'learned': False,
                          't': _now_cst()})
    return pairs


def load_pairs():
    if not PAIRS.exists():
        return []
    return [json.loads(l) for l in PAIRS.read_text(encoding='utf-8').splitlines() if l.strip()]


def save_pairs(rows):
    PAIRS.parent.mkdir(parents=True, exist_ok=True)
    PAIRS.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')


def lessons_hint(max_chars=1500, path=None):
    """给 groupchat 用: 只取各条「学到」要点, 新的在前, 截断到 max_chars.
    v3.12 (2026-11-26): 分两类 —— 以「[用户]」开头的是用户明确指定的事实/措辞/文风/禁用规则, 照做且不受流量结果影响;
    其余都是从改稿里推出来的传播写法, 只算待验证假设, 跟真实高流量样板冲突时以样板为准. 总长仍 ≤ max_chars."""
    lp = Path(path) if path else LESSONS
    if not lp.exists():
        return ''
    txt = lp.read_text(encoding='utf-8')
    blocks = re.split(r'\n(?=## )', txt)
    items = []
    for b in reversed(blocks):
        m = re.search(r'学到:\n((?:- .*\n?)+)', b)
        if m:
            items.extend(l.strip() for l in m.group(1).splitlines() if l.strip())
    # 18:19 用户: 表情按本号规则, 终版里的 😅 是 Gemini 不知规则加的, 不学
    user = ['- [用户] 表情以本号规则为准: 不用 🤡 😅 😂, 🤣 可用; 用户终版里出现的 😅 是外部改稿带进来的, 不学']
    hyp = []
    seen = {user[0], '- 表情以本号规则为准: 不用 🤡 😅 😂, 🤣 可用; 用户终版里出现的 😅 是外部改稿带进来的, 不学'}
    for it in items:
        if it in seen:
            continue
        seen.add(it)
        (user if it.startswith('- [用户]') else hyp).append(it)
    h1 = '用户明确规则 (照做, 不随流量改):'
    h2 = '写法假设 (从改稿推出, 待流量验证; 跟真实高流量样板冲突时以样板为准):'
    out = [h1]
    for it in user:
        if sum(len(x) + 1 for x in out) + len(it) > max_chars:
            break
        out.append(it)
    if hyp and sum(len(x) + 1 for x in out) + len(h2) < max_chars:
        out.append(h2)
        for it in hyp:
            if sum(len(x) + 1 for x in out) + len(it) > max_chars:
                break
            out.append(it)
    return '\n'.join(out)


def traffic_review(days=3, base=None):
    """v3.12 流量复盘清单 (给 23:40 复盘读, 只读): 本号近 N 天每条主帖 —— 交稿关联分类、24h 同龄浏览、配图、发帖时段、改稿对.
    原样发布的帖也在内 (不只学改过的稿). 正向经验门槛: 有 v24h 同龄值且 ≥3 倍固定分母; 低流量改稿只记反面/中性, 不提炼成正向经验.
    首发时差需要跨号同事件聚类, 这里拿不到, 一律标「未知」."""
    import datetime as _dt
    st = PB / 'state'
    links = {}
    if (st / 'post_links.jsonl').exists():
        for l in (st / 'post_links.jsonl').read_text(encoding='utf-8').split('\n'):
            if l.strip():
                r = json.loads(l)
                links[r['tweet_id']] = r
    pairs = {r['tweet_id']: r for r in load_pairs()}
    if base is None:
        bp = st / 'v312_baseline.json'
        base = json.loads(bp.read_text(encoding='utf-8')).get('median_v24h') if bp.exists() else None
    cut = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)
    out = []
    sp = PB / 'samples.jsonl'
    if not sp.exists():
        return out
    for l in sp.read_text(encoding='utf-8').split('\n'):
        if not l.strip():
            continue
        x = json.loads(l)
        if x.get('author') != HANDLE or x.get('is_reply') or x.get('gone'):
            continue
        c = _dt.datetime.strptime(x['created'], '%a %b %d %H:%M:%S %z %Y')
        if c < cut:
            continue
        v24 = (x.get('snaps') or {}).get('v24h') or {}
        lk = links.get(x['id']) or {}
        mult = round(v24['views'] / base, 2) if (base and v24.get('views') is not None) else None
        if not v24:
            gate = '未满 24h 同龄窗口或缺快照: 不下结论'
        elif base is None:
            gate = '基线未冻结: 只记现象, 不提炼正向经验'
        elif mult >= 3:
            gate = '可作正向经验候选 (仍要结合题材/配图/时段/首发时差判断, 不直接归功于改稿)'
        else:
            gate = '低于 3 倍: 不提炼成正向经验'
        out.append({'tweet_id': x['id'], 'posted_cst': c.astimezone(_dt.timezone(_dt.timedelta(hours=8))).strftime('%m-%d %H:%M'),
                    'category': lk.get('category', '未追踪'), 'draft_id': lk.get('draft_id') or lk.get('pending_draft_id'),
                    'topic': (x.get('tags') or {}).get('topic'), 'media': x.get('media'), 'v24h': v24.get('views'),
                    'v24h_age_h': v24.get('age_h'), 'mult_vs_baseline': mult, 'edit_pair': x['id'] in pairs,
                    'first_post_lag': '未知', 'lesson_gate': gate, 'text_head': (x.get('text') or '')[:40]})
    return sorted(out, key=lambda r: r['posted_cst'])


def main(argv):
    if '--traffic' in argv:
        for r in traffic_review():
            print(json.dumps(r, ensure_ascii=False))
        return 0
    if '--pending' in argv:
        for r in load_pairs():
            if not r.get('learned'):
                print(json.dumps(r, ensure_ascii=False))
        return 0
    if '--learned' in argv:
        ids = set(argv[argv.index('--learned') + 1:])
        rows = load_pairs()
        for r in rows:
            if r['tweet_id'] in ids:
                r['learned'] = True
        save_pairs(rows)
        print(f'marked {len(ids)}')
        return 0
    try:
        posts = fetch_posts()
    except Exception as e:
        print(f'SOURCE_ERR fxtwitter: {e!r}')
        return 1
    rows = load_pairs()
    have = {r['tweet_id'] for r in rows}
    new = [p for p in match(posts, load_drafts()) if p['tweet_id'] not in have]
    for p in new:
        print(json.dumps(p, ensure_ascii=False))
    if '--dry-run' not in argv and new:
        save_pairs(rows + new)
    print(f'NEW_PAIRS {len(new)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
