#!/usr/bin/env python3
"""外网大 V 突发筛题与纯净事实表生成管线 v3:
1. 只从成功抓回完整原帖的候选中挑 1 条 BIG=YES 真大事;
2. 过滤 topic_block 与近 72h 已交记录;
3. 写出纯管道格式 facts 文件(绝不混入 === 原帖原文 === 污染下游解析), 落盘后仅标记所选 ID 为 seen, 输出 FACTS_READY 交统一写审链!
"""
import datetime as dt, json, os, re, subprocess, sys, urllib.request
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bigv_alert, hardrules, llm, url_cache, vision_facts
from concurrent.futures import ThreadPoolExecutor


def _refill_pool():
    """SILENT 时顺手后台补题材池 (用户 2026-11-25 15:46); 不阻塞、不报错。"""
    if os.environ.get('HARK_NO_REFILL'):
        return
    try:
        subprocess.Popen([sys.executable, str(Path(__file__).with_name('pool_feed.py')), 'feed'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass


def fetch_tweet_detail(tid):
    """带 30 分钟 url_cache (与 review 共用, 失败/异常不缓存); verify 可整体替换 FETCH_DETAIL_FN."""
    return url_cache.cached(f'bigv_detail:{tid}', lambda: _fetch_tweet_detail_raw(tid))


def _fetch_tweet_detail_raw(tid):
    req = urllib.request.Request(f'https://api.fxtwitter.com/status/{tid}', headers={'User-Agent': 'hark-agent/1.0'})
    d = json.load(urllib.request.urlopen(req, timeout=20))['tweet']
    q = d.get('quote') or {}
    quote_photos = vision_facts.photo_urls(q)
    return {
        'id': str(tid),
        'url': d.get('url') or f"https://x.com/{d['author']['screen_name']}/status/{tid}",
        'author': d['author']['screen_name'],
        'followers': d['author'].get('followers', 0),
        'created_at': d.get('created_at', ''),
        'text': (d.get('text') or '')[:1200],
        'quote': f"@{q['author']['screen_name']}: {q.get('text','')[:400]}" if q.get('author') else '',
        'created_ts': d.get('created_timestamp') or 0,
        'quote_ts': q.get('created_timestamp') or 0,
        'quote_text': (q.get('text') or '')[:1200],
        'photos': vision_facts.photo_urls(d),
        'quote_photos': quote_photos,
        'quote_url': vision_facts.post_link(q) if quote_photos else '',
    }


FETCH_DETAIL_FN = fetch_tweet_detail

# 用户 2026-11-26 14:00: 高管转发 >2h 旧帖、纯 ToB 企业通稿一律 BIG=NO
STALE_QUOTE_SEC = 2 * 3600
TOB_RE = re.compile(
    r'contact (?:our )?sales|request (?:early )?access|apply (?:for|to) (?:early )?access|join the waitlist'
    r'|(?:small|select|limited) (?:group|set|number) of (?:enterprise |business )?customers'
    r'|reach out to @\w+ if interested|public sector|government (?:agencies|customers)'
    r'|联系销售|申请内测|申请试用|政企|企业客户|小范围客户', re.I)


def hard_no_reason(v, now_ts=None):
    """确定性 BIG=NO 闸门; 返回原因或空串. 以帖子自身时间为准(无则当前)."""
    qts = v.get('quote_ts') or 0
    if qts:
        ref = v.get('created_ts') or now_ts or dt.datetime.now().timestamp()
        if ref - qts > STALE_QUOTE_SEC:
            return f'转发/引用的是 {(ref - qts) / 3600:.1f}h 前旧帖'
    txt = f"{v.get('text', '')}\n{v.get('quote_text', '')}"
    m = TOB_RE.search(txt)
    if m:
        return f'纯 ToB 企业通稿({m.group(0)})'
    return ''


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    win = args[0] if args else '60'
    p_alert = subprocess.run([sys.executable, str(hardrules.tools_dir() / 'bigv_alert.py'), str(win)],
                             capture_output=True, text=True, encoding='utf-8')
    alert = p_alert.stdout.strip()
    if p_alert.returncode == 2 or 'SOURCE_ERR' in alert:
        print(f'RETRY {alert}')
        return 2
    if 'NO_ALERT' in alert or not alert:
        _refill_pool()
        print('SILENT 无起速突发帖')
        return 0

    tids = list(dict.fromkeys(re.findall(r'https://x\.com/\S+/status/(\d+)', alert)))[:5]
    fetched = {}
    if tids:  # 2026-11-25 并发抓候选 (按 tids 原顺序收结果, 单条失败照旧跳过)
        fn = FETCH_DETAIL_FN  # 调用时再取, 保留 verify 的注入点
        with ThreadPoolExecutor(max_workers=min(5, len(tids))) as ex:
            futs = [(tid, ex.submit(fn, tid)) for tid in tids]
            for tid, fu in futs:
                try:
                    fetched[tid] = fu.result()
                except Exception:
                    pass
    if not fetched:
        print('RETRY 候选原帖均抓取失败, 本轮不记 seen 下轮重抓')
        return 2

    pb = hardrules.playbook_dir()
    ledger_tail = '\n'.join((pb / 'ledger_1114.md').read_text(encoding='utf-8').splitlines()[-25:]) if (pb / 'ledger_1114.md').exists() else ''
    blocks = [l.split('|')[0].strip() for l in (pb / 'topic_block.txt').read_text(encoding='utf-8').splitlines()
              if l.strip() and '已交' not in l] if (pb / 'topic_block.txt').exists() else []

    ctx_str = '\n\n'.join(
        f"[ID={k}] URL={v['url']} @{v['author']} ({v['followers']}粉) {v['created_at']}\n正文: {v['text']}\n引用: {v['quote'] or '无'}\n配图: {v['photos'] or '无'}"
        for k, v in fetched.items()
    )
    prompt = (
        f"你是 @VeknQAQ 突发选题编辑。从下列已抓回全文的外网起速帖中挑最值得立刻抢发的 1 条真大事, 或判 NONE。\n"
        f"必须剔除: ① 非 AI 话题; ② 普通寒暄/鸡汤/广告; ③ 台账近期已交过或命中禁词表 {blocks} 的同事件; ④ 看不懂图就没法写的纯无字梗图; ⑤ 高管转发/引用超过 2 小时的旧帖(含自家公告); ⑥ 「联系销售/申请内测/小范围客户测试/政企安全合作」类纯 ToB 企业通稿。以上一律 BIG=NO。\n"
        f"=== 已抓回候选详情 ===\n{ctx_str}\n\n=== 近期台账 ===\n{ledger_tail}\n\n"
        f"严格输出格式:\n若都不够格: 只输出一行 `NONE 原因`\n若选中:\n"
        f"MAD 判定: 只有稿件要直接骂/喷某家公司或某个具体人物时才填 YES; 对突破/新闻的震惊、感叹号、惊呼、调侃自己一律填 NO。\n"
        f"PICK <必须填写上面存在的 ID 数字>\nEVENT <英文短横线事件锚点, 如 opus-56-release>\nBIG <YES 或 NO>\nMAD <YES 或 NO>\nFACTS\n"
        f"<每行严格 4 栏: 说法 | 原帖URL | 英文原句摘引(勿改字) | 确认或单源>"
    )
    _, pick = llm.pick_call(prompt)
    if not pick:
        print('RETRY 筛题模型未返回')
        return 2
    if pick.strip().startswith('NONE') or 'FACTS' not in pick:
        # 明确判定不值得抢的候选标记 seen 避免每 20 分钟重复审同一批水帖
        for tid in fetched:
            bigv_alert.mark_seen(tid)
        _refill_pool()
        print('SILENT 无够格突发大事')
        return 0

    g = lambda k: (re.search(rf'^{k}\s+(.+)$', pick, re.M) or [None, ''])[1].strip()
    pid = re.sub(r'\D', '', g('PICK'))
    if pid not in fetched:
        print(f'RETRY 模型选中的 ID({pid})不在已抓取列表内')
        return 2
    if g('BIG').upper() != 'YES':
        bigv_alert.mark_seen(pid)
        _refill_pool()
        print('SILENT 非核心大事(BIG=NO)')
        return 0

    chosen = fetched[pid]
    why = hard_no_reason(chosen)
    if why:
        bigv_alert.mark_seen(pid)
        _refill_pool()
        print(f'SILENT 非核心大事(BIG=NO: {why})')
        return 0
    raw_facts = [l.strip() for l in pick.split('FACTS', 1)[1].strip().splitlines() if l.count('|') >= 3]
    clean_facts = []
    for l in raw_facts:
        parts = [x.strip() for x in l.split('|')]
        parts[1] = chosen['url']  # 强制锁定为已抓取的真实原帖 URL
        clean_facts.append(' | '.join(parts))
    if not clean_facts:
        print('RETRY 未提取到合格四栏事实行')
        return 2

    wk = hardrules.work_dir()
    wk.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime('%Y%m%d_%H%M')
    facts_p = wk / f'gc_facts_bigv_{ts}_{pid[-6:]}.txt'
    facts_p.write_text('\n'.join(clean_facts) + '\n', encoding='utf-8')
    photos, quote_photos = chosen['photos'], chosen.get('quote_photos', ())
    images = ''
    if photos or quote_photos:
        images = vision_facts.source_images(photos, quote_photos, post_url=chosen['url'],
                                            quote_url=chosen.get('quote_url', ''), extract=True)
    bigv_alert.mark_seen(pid)
    ev = re.sub(r'[^a-z0-9\-]', '-', g('EVENT').lower()).strip('-') or f'bigv-{pid[-6:]}'
    print(f"FACTS_READY\nEVENT={ev}\nURL={chosen['url']}\nMAD={g('MAD').upper()}\nFACTS_FILE={facts_p}{images}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
