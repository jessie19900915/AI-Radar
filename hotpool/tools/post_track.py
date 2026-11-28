#!/usr/bin/env python3
"""交稿 → 真实发帖 关联记录 (v3.12, 2026-11-26). 只读 deliveries / samples, 不改 ready.py 状态机与审稿凭据.

python3 post_track.py snapshot             # 把 delivered/void 稿正文+元数据存进 state/draft_texts.jsonl (housekeep 删 work/ 前自动调)
python3 post_track.py run [--since ISO]    # snapshot + 用本号真实主帖(samples.jsonl) 匹配交稿, 写 state/post_links.jsonl
python3 post_track.py confirm <tweet_id> <draft_id|-> <分类> "<证据: 用户原话/台账行>"   # 人工确认, 自动匹配永不覆盖
python3 post_track.py stats [--day YYYY-MM-DD] [--days 7]   # 每日: 本号整体 vs Hark 关联帖 (一帖只算一次)

分类 (每条真实帖一行, 按 tweet_id 去重):
  原样发布  sim≥0.85            改稿发布  0.50≤sim<0.85
  同题重写  0.35≤sim<0.50 且命中稿件实体 ≥1 (有实打实的文字承接)
  同题待确认 sim<0.35 但命中稿件独有实体 ≥2 (或 1 个全库 ≤2 份稿才有的稀有实体且 12h 内), 交稿后 24h 内
            —— 不能确认来自 Hark, 不计入 Hark 成绩; 用户/台账确认后用 confirm 改判
  独立发帖  交稿后 48h 内没有任何够格的候选
已删帖 (status 接口 404, samples 标 gone) 记 deleted=true, 不进任何统计.
草稿侧: delivered 稿没有任何 原样/改稿/同题重写 帖 → 未匹配 (≠ 未发布, 更 ≠ 扑街).
相似度复用 learn_edits.sim. 归因只在 发帖时间 ≥ 稿件 ready 时间 (t) 时成立.
"""
import json, sys, time, re, statistics, datetime as dt
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import file_lock, atomic_write_jsonl
import learn_edits

CST = dt.timezone(dt.timedelta(hours=8))
OWN = 'VeknQAQ'
EXACT, EDITED, REWRITE = 0.85, 0.50, 0.35
MAX_LAG_H = 48
PENDING_LAG_H = 24
ATTRIB = ('原样发布', '改稿发布', '同题重写')
CATS = ATTRIB + ('同题待确认', '独立发帖')
GENERIC = {'grok', 'utc', 'ceo', 'ai', 'agent', 'api', 'pro', 'max', 'x', 'gpt', 'token', 'llm', 'app'}


_PB = None   # 调用方可指定 playbook 目录 (housekeep 带参调用时用)


def st_dir():
    return (Path(_PB) if _PB else hardrules.playbook_dir()) / 'state'


def P(name):
    return st_dir() / name


def read_jsonl(p):
    p = Path(p)
    if not p.exists():
        return []
    out = []
    for l in p.read_text(encoding='utf-8').split('\n'):   # 只按 \n 切, 防 \u2028 切断
        if l.strip():
            try:
                out.append(json.loads(l))
            except Exception:
                pass
    return out


def parse_cst(s):
    return dt.datetime.strptime(s, '%Y-%m-%d %H:%M').replace(tzinfo=CST)


def tw_time(s):
    return dt.datetime.strptime(s, '%a %b %d %H:%M:%S %z %Y')


# ---------- 稿件正文快照 ----------
def deliveries():
    rows = read_jsonl(P('deliveries.jsonl'))
    arch = st_dir().parent / 'archive'
    for f in sorted(arch.glob('deliveries_*.jsonl')) if arch.exists() else []:
        rows = read_jsonl(f) + rows
    seen, out = set(), []
    for r in reversed(rows):          # 同 draft_id 以最新一行为准
        if r.get('draft_id') in seen:
            continue
        seen.add(r.get('draft_id'))
        out.append(r)
    return list(reversed(out))


def snapshot(playbook_dir=None):
    """delivered / void 稿存正文. 已存的不覆盖正文, 只更新状态. 返回新存条数."""
    global _PB
    if playbook_dir:
        _PB = playbook_dir
    have = {r['draft_id']: r for r in read_jsonl(P('draft_texts.jsonl'))}
    new = 0
    pend = {}
    for d in deliveries():
        if d.get('status') not in ('delivered', 'void'):
            continue
        did = d['draft_id']
        meta = {k: d.get(k) for k in ('mode', 'angle', 'event', 'entities', 't', 't_delivered', 'ts', 'status', 'urls')}
        if did in have:
            if have[did].get('status') != d.get('status'):
                pend[did] = dict(have[did], status=d.get('status'))
            continue
        p = Path(d.get('path') or '')
        if not p.is_absolute():
            p = hardrules.ws() / p
        if not p.exists():
            continue
        pend[did] = dict(meta, draft_id=did, text=p.read_text(encoding='utf-8').strip(), saved_at=time.time())
        new += 1
    if pend:
        with file_lock(P('draft_texts.lock')):
            cur = {r['draft_id']: r for r in read_jsonl(P('draft_texts.jsonl'))}
            for did, r in pend.items():
                if did in cur and 'text' in cur[did]:
                    cur[did]['status'] = r.get('status')
                else:
                    cur[did] = r
            atomic_write_jsonl(P('draft_texts.jsonl'), list(cur.values()))
    return new


def drafts():
    out = []
    for r in read_jsonl(P('draft_texts.jsonl')):
        if r.get('status') != 'delivered' or not r.get('text'):
            continue
        try:
            r['_t'] = parse_cst(r.get('t') or r.get('t_delivered'))
        except Exception:
            continue
        out.append(r)
    return out


def distinct_entities(ds):
    """稿件实体去掉数字/过短/通用词/在 >15% 稿里都出现的高频词, 剩下才算 '独有实体'."""
    df = Counter()
    for d in ds:
        for e in set((d.get('entities') or [])):
            df[e.lower()] += 1
    cap = max(2, int(0.15 * len(ds)))
    res = {'_df': df}
    for d in ds:
        es = set()
        for e in d.get('entities') or []:
            e = e.lower().strip('.')
            if e in GENERIC or re.fullmatch(r'[\d.%,]+', e) or (e.isascii() and len(e) < 3) or df[e] > cap:
                continue
            es.add(e)
        res[d['draft_id']] = es
    return res


# ---------- 本号真实主帖 ----------
def own_posts(since=None):
    rows = []
    sp = Path(__import__('os').environ.get('VEKN_SAMPLES') or (hardrules.playbook_dir() / 'samples.jsonl'))
    for x in read_jsonl(sp):
        if x.get('author', '').lower() != OWN.lower() or x.get('is_reply'):
            continue
        t = tw_time(x['created'])
        if since and t < since:
            continue
        rows.append(dict(x, _t=t))
    return sorted(rows, key=lambda x: x['_t'])


def views_of(x):
    """优先 24h 同龄快照; 没有就最新观测 (标帖龄与口径)."""
    sn = (x.get('snaps') or {}).get('v24h')
    if sn and sn.get('views') is not None:
        return sn['views'], 'v24h', sn.get('age_h')
    ob = x.get('obs_last')
    if ob and ob.get('views') is not None:
        return ob['views'], 'latest', ob.get('age_h')
    for k in ('final_views', 'last_views', 'first_views'):
        if x.get(k) is not None:
            return x[k], k, x.get('final_age_h') if k == 'final_views' else None
    return None, None, None


# ---------- 匹配 ----------
def classify(post, ds, ents, edit_pairs):
    cands = []
    for d in ds:
        lag = (post['_t'] - d['_t']).total_seconds() / 3600
        if lag < 0 or lag > MAX_LAG_H:      # 只认交稿之后的发帖
            continue
        s = learn_edits.sim(post.get('text', ''), d['text'])
        low = (post.get('text') or '').lower()
        hits = sorted(e for e in ents.get(d['draft_id'], ()) if e in low)
        cands.append({'draft_id': d['draft_id'], 'sim': round(s, 3), 'hits': hits, 'lag_h': round(lag, 2)})
    cands.sort(key=lambda c: (c['sim'], len(c['hits'])), reverse=True)
    best = cands[0] if cands else None
    ep = edit_pairs.get(post['id'])
    if best and best['sim'] >= EXACT:
        return '原样发布', best, 'sim', 'high', cands
    if best and best['sim'] >= EDITED:
        return '改稿发布', best, 'sim', 'high' if best['sim'] >= 0.65 else 'medium', cands
    if ep and any(c['draft_id'] == ep['draft_id'] for c in cands):
        c = next(c for c in cands if c['draft_id'] == ep['draft_id'])
        return '改稿发布', c, 'edit_pairs', 'medium', cands
    if best and best['sim'] >= REWRITE and best['hits']:
        return '同题重写', best, 'sim+entity', 'medium', cands
    df = ents.get('_df') or {}
    # 同题待确认: 命中 ≥2 个独有实体; 或命中 1 个极稀有实体 (全部交稿里 ≤2 份出现) 且 12h 内发
    pend = [c for c in cands if c['lag_h'] <= PENDING_LAG_H and
            (len(c['hits']) >= 2 or (c['hits'] and c['lag_h'] <= 12 and min(df.get(h, 99) for h in c['hits']) <= 2))]
    if pend:
        pend.sort(key=lambda c: (len(c['hits']), c['sim']), reverse=True)
        return '同题待确认', pend[0], 'entity', 'low', cands
    return '独立发帖', None, 'none', '-', cands


def run(since=None):
    snapshot()
    ds = drafts()
    dmap = {d['draft_id']: d for d in ds}
    ents = distinct_entities(ds)
    eps = {r['tweet_id']: r for r in read_jsonl(P('edit_pairs.jsonl'))}
    if since is None and ds:
        since = min(d['_t'] for d in ds)
    rows = {}
    for p in own_posts(since):
        cat, best, how, conf, cands = classify(p, ds, ents, eps)
        v, vsrc, vage = views_of(p)
        d = dmap.get(best['draft_id']) if best else None
        rows[p['id']] = {
            'tweet_id': p['id'], 't_posted': p['_t'].astimezone(CST).strftime('%Y-%m-%d %H:%M'),
            'category': cat, 'draft_id': best['draft_id'] if best and cat in ATTRIB else None,
            'pending_draft_id': best['draft_id'] if cat == '同题待确认' else None,
            'sim': best['sim'] if best else None, 'entity_hits': best['hits'] if best else [],
            'lag_h': best['lag_h'] if best else None, 'match_method': how, 'confidence': conf,
            't_delivered': (d.get('t_delivered') or d.get('t')) if d else None,
            'mode': d.get('mode') if d else None, 'angle': d.get('angle') if d else None,
            'event': d.get('event') if d else None, 'topic': (p.get('tags') or {}).get('topic'),
            'views': v, 'views_src': vsrc, 'views_age_h': vage, 'text_head': (p.get('text') or '')[:60],
            'top_candidates': cands[:3], 'deleted': bool(p.get('gone')), 'manual': False, 'updated': dt.datetime.now(CST).strftime('%Y-%m-%d %H:%M')}
    with file_lock(P('post_links.lock')):
        cur = {r['tweet_id']: r for r in read_jsonl(P('post_links.jsonl'))}
        for i, r in rows.items():
            if cur.get(i, {}).get('manual'):
                m = cur[i]
                m.update({k: r[k] for k in ('views', 'views_src', 'views_age_h', 'topic', 'deleted')}); m.setdefault('t_posted', r['t_posted']); m.setdefault('text_head', r['text_head'])
                continue
            cur[i] = r
        atomic_write_jsonl(P('post_links.jsonl'), sorted(cur.values(), key=lambda r: r.get('t_posted') or ''))
    return summary(ds)


def confirm(tweet_id, draft_id, cat, evidence):
    assert cat in CATS, f'分类须为 {CATS}'
    with file_lock(P('post_links.lock')):
        cur = {r['tweet_id']: r for r in read_jsonl(P('post_links.jsonl'))}
        r = cur.get(tweet_id, {'tweet_id': tweet_id})
        if cat in ATTRIB and draft_id not in (None, '-'):
            d = {x['draft_id']: x for x in drafts()}.get(draft_id)
            if d and r.get('t_posted') and parse_cst(r['t_posted']) < d['_t']:
                raise SystemExit('拒绝: 发帖早于交稿, 不能归因')
        r.update(category=cat, draft_id=None if draft_id in (None, '-') or cat not in ATTRIB else draft_id,
                 pending_draft_id=None, match_method='manual', confidence='confirmed', manual=True, evidence=evidence,
                 updated=dt.datetime.now(CST).strftime('%Y-%m-%d %H:%M'))
        cur[tweet_id] = r
        atomic_write_jsonl(P('post_links.jsonl'), sorted(cur.values(), key=lambda r: r.get('t_posted') or ''))
    return r


def summary(ds=None):
    ds = ds if ds is not None else drafts()
    links = [r for r in read_jsonl(P('post_links.jsonl')) if not r.get('deleted')]
    linked = {}
    for r in links:
        if r['category'] in ATTRIB and r.get('draft_id'):
            linked.setdefault(r['draft_id'], []).append(r['tweet_id'])
    since = min((d['_t'] for d in ds), default=None)
    return {'posts': len(links), 'deleted_excluded': sum(1 for r in read_jsonl(P('post_links.jsonl')) if r.get('deleted')), 'by_category': dict(Counter(r['category'] for r in links)),
            'delivered_drafts': len(ds), 'drafts_linked': len(linked),
            'posts_linked': sum(len(v) for v in linked.values()),
            'drafts_multi_post': {k: v for k, v in linked.items() if len(v) > 1},
            'drafts_unmatched': len(ds) - len(linked), 'since': since.strftime('%Y-%m-%d %H:%M') if since else None}


def stats(day=None, days=7):
    links = [r for r in read_jsonl(P('post_links.jsonl')) if not r.get('deleted')]   # 已删帖不进流量统计
    ds = drafts()
    today = dt.datetime.now(CST).date()
    want = [day] if day else [str(today - dt.timedelta(days=i)) for i in range(days)]
    out = []
    for dd in want:
        rs = [r for r in links if (r.get('t_posted') or '')[:10] == dd]
        if not rs:
            continue
        def agg(sub):
            v = [r['views'] for r in sub if r.get('views') is not None]
            v24 = [r['views'] for r in sub if r.get('views_src') == 'v24h']
            return {'n': len(sub), 'median_any': statistics.median(v) if v else None, 'n_v24h': len(v24),
                    'median_v24h': statistics.median(v24) if v24 else None, 'sum_any': sum(v) if v else 0}
        hark = [r for r in rs if r['category'] in ATTRIB]
        dl = [d for d in ds if d['_t'].date().isoformat() == dd]
        linked = {r['draft_id'] for r in links if r['category'] in ATTRIB and r.get('draft_id')}
        out.append({'day': dd, 'account': agg(rs), 'hark_linked': agg(hark),
                    'pending': agg([r for r in rs if r['category'] == '同题待确认']),
                    'independent': agg([r for r in rs if r['category'] == '独立发帖']),
                    'delivered': len(dl), 'delivered_linked': sum(1 for d in dl if d['draft_id'] in linked),
                    'note': 'median_any 混合帖龄, 仅作背景; 正式比较用 median_v24h'})
    return out


def main(a):
    if not a:
        print(__doc__)
        return 2
    if a[0] == 'snapshot':
        print(json.dumps({'snapshot_new': snapshot()}))
    elif a[0] == 'run':
        since = dt.datetime.fromisoformat(a[a.index('--since') + 1]) if '--since' in a else None
        print(json.dumps(run(since), ensure_ascii=False))
    elif a[0] == 'confirm':
        print(json.dumps(confirm(a[1], a[2], a[3], a[4] if len(a) > 4 else ''), ensure_ascii=False))
    elif a[0] == 'stats':
        print(json.dumps(stats(a[a.index('--day') + 1] if '--day' in a else None,
                               int(a[a.index('--days') + 1]) if '--days' in a else 7), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
