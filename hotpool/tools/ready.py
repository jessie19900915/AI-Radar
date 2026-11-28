#!/usr/bin/env python3
"""统一交稿、五维多角度防撞与互斥台账入口 v3:
用法:
  python3 tools/ready.py <稿_r.txt> [--angle news_cut|doc_dig|versus_vote|meme_roast|user_pitfall] [--followup <说明>]
  python3 tools/ready.py --ack <定稿路径或稿ID> [--nonce <nonce>]
  python3 tools/ready.py --void <定稿路径或稿ID> [原因] [--nonce <nonce>]
  python3 tools/ready.py --note <稿ID> "<用户纠正原话>"
"""
import argparse, hashlib, json, os, re, sys, time
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules, lint_draft, daily_main
from fs_util import atomic_write_jsonl, file_lock

VALID_ANGLES = ('news_cut', 'doc_dig', 'versus_vote', 'meme_roast', 'user_pitfall', 'story_touch')
STOP_ENTITIES = {'ai', 'llm', 'api', 'app', 'pro', 'plus', 'max', 'code', 'model', 'agent', 'the', 'and', 'for'}


def bj(ts=None):
    return time.strftime('%Y-%m-%d %H:%M', time.gmtime((ts if ts is not None else time.time()) + 8 * 3600))


def norm_url(u):
    p = urlsplit(u.strip())
    host = re.sub(r'^(?:www|mobile|api)\.', '', (p.hostname or '').lower())
    if host in {'x.com', 'twitter.com', 'fxtwitter.com', 'vxtwitter.com', 'fixupx.com'}:
        m = re.search(r'/status(?:es)?/(\d+)', p.path)
        if m:
            return f'x:{m.group(1)}'
    return f"{host}{p.path.rstrip('/')}".lower()


def extract_entities(event_name, claims, body):
    blob = f"{event_name} {' '.join(claims)} {body}".lower()
    en = {w for w in re.findall(r'[a-z][a-z0-9.\-]{2,}', blob) if w not in STOP_ENTITIES}
    nums = set(re.findall(r'\b\d{3,}\b|\d+(?:\.\d+)?(?:亿|万|%)', blob))
    cn_names = set(re.findall(r'(梁文锋|黄仁勋|奥特曼|老马|达里奥|黎曼|思科|字节|豆包|千问|文心|百度|三星)', blob))
    return sorted(en | nums | cn_names)


# 2026-11-25 14:46: 公司与自家产品算同一个实体 (anthropic+claude 不该凑成 2 个实体把不同事件误判为同事件)
ENTITY_ALIAS = {'claude': 'anthropic', 'gpt': 'openai', 'chatgpt': 'openai', 'codex': 'openai', 'sora': 'openai',
                'gemini': 'google', 'deepmind': 'google', 'antigravity': 'google', 'grok': 'xai',
                'llama': 'meta', 'qwen': 'alibaba', '千问': 'alibaba', '豆包': '字节', 'copilot': 'microsoft'}


def canon_entities(ents):
    return {ENTITY_ALIAS.get(e, e) for e in ents}


# 2026-11-26 14:22 用户: 通用厂商/模型词仍算实体, 但仅凭它们重合不能判同事件, 须有具体事件证据
# (具体事件词, 或 ≥2 个特征数字: 带小数 / ≥4 位整数 / 万亿)
GENERIC_ENTITIES = {'openai', 'anthropic', 'google', 'xai', 'meta', 'alibaba', 'microsoft', 'deepseek', 'kimi',
                    'cursor', 'astra', 'sol', 'luna', 'opus', 'sonnet', 'haiku', 'fable', 'neon', 'carbon',
                    'hydrogen', 'argon', 'github', '字节'}
_GENERIC_VER_RE = re.compile(r'^(?:gpt|claude|gemini|grok|qwen|kimi|deepseek|opus|sonnet|haiku|fable|neon|carbon'
                             r'|hydrogen|argon|astra|sol|luna|llama|k)[-.]?[0-9][0-9.]*[a-z]*$')
_NUM_RE = re.compile(r'^\d+(?:\.\d+)?(?:%|万|亿)?$')


def _is_generic(e):
    return e in GENERIC_ENTITIES or bool(_GENERIC_VER_RE.match(e))


def _is_strong_num(e):
    if re.fullmatch(r'(?:19|20)\d\d', e):  # 年份不算特征数字
        return False
    return bool(re.search(r'\.\d|万|亿', e)) or (e.isdigit() and len(e) >= 4)


def entity_same_event(a, b):
    inter = canon_entities(a) & canon_entities(b)
    if len(inter) < 2:
        return False
    specific = {e for e in inter if not _is_generic(e)}
    words = {e for e in specific if not _NUM_RE.match(e)}
    strong_nums = {e for e in specific - words if _is_strong_num(e)}
    return bool(words) or len(strong_nums) >= 2


def main(argv=None):
    ap = argparse.ArgumentParser()
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument('draft', nargs='?')
    grp.add_argument('--ack', metavar='ID_OR_PATH')
    grp.add_argument('--void', nargs='+', metavar='ID_OR_PATH')
    grp.add_argument('--note', nargs=2, metavar=('DRAFT_ID', 'CORRECTION'))
    ap.add_argument('--nonce', default=None)
    ap.add_argument('--angle', choices=VALID_ANGLES, default=None,
                    help='同题多角度连打时必传未用过的正交角度码')
    ap.add_argument('--followup', default=None, help='确有重大后续进展时传具体新进展说明')
    ap.add_argument('--any-time', action='store_true')
    # 2026-11-27 23:15 用户: 当日主线第 4 条起或复用角度, 须挂增量 (新源 URL / 亲测或源码截图 / 新算账或新步骤切口)
    ap.add_argument('--incr-url', default=None, help='主线增量: 新源 URL (同事件此前没用过)')
    ap.add_argument('--incr-shot', default=None, help='主线增量: 亲测/源码截图路径 (文件须存在)')
    ap.add_argument('--incr-cut', choices=('calc', 'steps'), default=None, help='主线增量: 新算账(calc)/新步骤(steps)切口')
    ap.add_argument('--incr-note', default='', help='增量说明')
    ns = ap.parse_args(argv)

    pb = hardrules.playbook_dir()
    st = pb / 'state'
    dl = st / 'deliveries.jsonl'
    lock = st / 'deliveries.lock'
    log_p = pb / 'review_log.md'
    ledger_p = pb / 'ledger_1114.md'
    block_p = pb / 'topic_block.txt'
    st.mkdir(parents=True, exist_ok=True)

    def load_rows():
        return [json.loads(l) for l in dl.read_text(encoding='utf-8').splitlines() if l.strip()] if dl.exists() else []

    def append_ledger(status, did, angle='-', event='-', urls=(), path='-', note=''):
        ledger_p.parent.mkdir(parents=True, exist_ok=True)
        u_str = urls[0] if urls else '-'
        row = f"{bj()} CST | {status} | {angle} | {event} | {u_str} | {path} | 写:Hark | 审:PASS | {note}\n"
        with ledger_p.open('a', encoding='utf-8') as f:
            f.write(row)

    with file_lock(lock):
        now_ts = time.time()
        now = bj(now_ts)
        rows = load_rows()

        if ns.note:
            did, corr = ns.note
            append_ledger('待复盘', did, note=corr)
            print(f'OK 已加锁记入台账待复盘: {did}')
            return 0

        if ns.ack or ns.void:
            target = ns.ack if ns.ack else ns.void[0]
            reason = '' if ns.ack else ' '.join(ns.void[1:])
            t_path = str(Path(target).resolve()) if (target.endswith('.txt') or '/' in target or '\\' in target) else None
            hits = [r for r in rows if (r['path'] == t_path if t_path else r['draft_id'] == target)
                    and r['status'] in ('pending', 'delivered') and not r.get('t_void')
                    and (ns.nonce is None or r.get('nonce') == ns.nonce)]
            if ns.ack:
                if not hits:
                    print(f'FAIL {target} 没有可确认记录')
                    return 1
                r = hits[-1]
                if r['status'] == 'pending':
                    r['status'] = 'delivered'
                    r['t_delivered'] = now
                    atomic_write_jsonl(dl, rows)
                    append_ledger('DRAFT_READY', r['draft_id'], r.get('angle', '-'), r['event'], r['urls'], r['path'], '已交用户')
                print(f"OK {r['draft_id']} → delivered")
                return 0
            else:
                if not hits and t_path and Path(t_path + '.reviewed').exists():
                    Path(t_path + '.reviewed').unlink(missing_ok=True)
                    append_ledger('VOID', Path(t_path).stem, path=t_path, note=reason or '未登记直接作废凭据')
                    print(f'OK 已作废未登记凭据 {t_path}')
                    return 0
                if not hits:
                    print(f'FAIL {target} 没有可作废记录')
                    return 1
                for r in hits:
                    r['t_void'] = now
                    r['void_note'] = reason
                    if r['status'] == 'pending':
                        r['status'] = 'void'
                    Path(r['path'] + '.reviewed').unlink(missing_ok=True)
                    append_ledger('待复盘', r['draft_id'], r.get('angle', '-'), r['event'], r['urls'], r['path'], f'作废:{reason}')
                atomic_write_jsonl(dl, rows)
                print(f"OK {hits[-1]['draft_id']} → void")
                return 0

        rules = hardrules.load()
        if not ns.any_time and hardrules.quiet_now(rules, now_ts):
            print(f'FAIL 现在北京时间 {now[-5:]} 在静默时段 {rules["QUIET"]}, 不交稿')
            return 1

        pend = [r for r in rows if r['status'] == 'pending']
        if pend:
            p0 = pend[0]
            print(f"FAIL 交付待确认: {p0['draft_id']} ({p0['t']}) 尚未确认; 请先核聊天记录执行 --ack 或 --void")
            return 1

        p_abs = str(Path(ns.draft).resolve())
        rp = Path(p_abs + '.reviewed')
        if not rp.exists() or not Path(p_abs).exists():
            print('FAIL 没有审稿凭据或定稿不存在, 先跑 tools/review.py')
            return 1
        try:
            c = json.loads(rp.read_text(encoding='utf-8'))
        except Exception:
            print('FAIL 凭据损坏, 重跑 review.py')
            return 1

        body = Path(p_abs).read_text(encoding='utf-8').strip()
        h = hashlib.md5(body.encode('utf-8')).hexdigest()
        if c.get('text_hash') != h:
            print('FAIL 正文和审过的不一致, 重审')
            return 1
        fp = Path(c.get('facts_path', ''))
        if not fp.exists() or hashlib.md5(fp.read_text(encoding='utf-8').encode('utf-8')).hexdigest() != c.get('facts_hash'):
            print('FAIL 事实表变了, 重审')
            return 1
        if c.get('rules_version') != rules['_version']:
            print('FAIL 核心卡规则已更新, 请重审')
            return 1
        if not (0 <= now_ts - float(c.get('ts', 0)) <= 12 * 3600):
            print('FAIL 审稿凭据已超过 12 小时, 重审')
            return 1
        log_txt = log_p.read_text(encoding='utf-8') if log_p.exists() else ''
        if f"| {p_abs} | {h} | {c.get('nonce')} | {c.get('event')}" not in log_txt:
            print('FAIL review_log 缺少本次审稿签发记录')
            return 1

        if block_p.exists():
            for bl in block_p.read_text(encoding='utf-8').splitlines():
                if '|' in bl and '已交' in bl:
                    continue  # 兼容旧残留流水行, 只拦真禁词
                kw = bl.split('|')[0].replace('关键词', '').strip()
                if kw and len(kw) >= 2 and (kw.lower() in body.lower() or kw.lower() in c['event'].lower()):
                    print(f'FAIL 命中手工禁题表 topic_block: {kw}')
                    return 1

        active_rows = [r for r in rows if r['status'] in ('pending', 'delivered') and not r.get('t_void')]
        if any(r['hash'] == h for r in active_rows):
            print('FAIL 相同正文已交过')
            return 1

        default_angle = 'meme_roast' if c.get('mode') == 'meme' else ('story_touch' if c.get('mode') == 'story' else 'news_cut')
        cur_angle = ns.angle or default_angle
        cur_urls = {norm_url(u) for u in c.get('urls', [])}
        cur_ents = set(extract_entities(c['event'], c.get('claims', []), body))

        same = []
        meme_related = []
        for r in active_rows:
            if now_ts - float(r.get('ts', now_ts)) > 72 * 3600:
                continue
            r_urls = {norm_url(u) for u in r.get('urls', [])}
            r_ents = set(r.get('entities', []))
            if r['event'].lower() == c['event'].lower():
                same.append(r)
            elif (cur_urls & r_urls) or entity_same_event(cur_ents, r_ents):
                if c.get('mode') == 'meme':
                    meme_related.append(r)  # 2026-11-25 13:38: 保底热点段子可围绕已发硬新闻的同一大厂/模型写新梗, 只查洗稿
                else:
                    same.append(r)

        today = now[:10]
        max_big = int(rules.get('MAX_BIG_EVENT_ANGLES', '3'))
        incr = {}
        main_ev = None
        if same:
            today_same = [r for r in same if r['t'][:10] == today]
            used_angles = {r.get('angle', 'news_cut') for r in same}
            # 2026-11-27 23:15 用户: 当日主线 (state/daily_main.json) 单日上限默认 6, 前 3 条走正交角度正常放行,
            # 第 4 条起或复用同一角度须挂增量; 同一源 URL 不得重复当增量; 7 字反洗稿保留
            main_ev = daily_main.find(c['event'], pb, now_ts)
            if main_ev is None:
                for r in same:
                    main_ev = daily_main.find(r['event'], pb, now_ts)
                    if main_ev:
                        break
            if main_ev is not None:
                cap = int(main_ev.get('cap', daily_main.DEFAULT_CAP))
                if len(today_same) >= cap:
                    print(f"FAIL 今日主线 [{main_ev['event']}] 已达上限 {cap} 条 (用户点名追加才放宽)")
                    return 1
                need_incr = len(today_same) >= 3 or (ns.angle is not None and cur_angle in used_angles)
                if ns.angle is None and not ns.followup and not need_incr:
                    remain = [a for a in VALID_ANGLES if a not in used_angles]
                    print(f"FAIL 今日主线同事件须显式传 --angle (未用: {'/'.join(remain)}); 第 4 条起或复用角度须挂 --incr-url/--incr-shot/--incr-cut")
                    return 1
                if need_incr or ns.angle is None:
                    used_urls = set()
                    used_cuts = set()
                    for r in same:
                        used_urls |= {norm_url(u) for u in r.get('urls', [])}
                        if r.get('incr', {}).get('url'):
                            used_urls.add(norm_url(r['incr']['url']))
                        if r.get('incr', {}).get('cut'):
                            used_cuts.add(r['incr']['cut'] + ':' + r['incr'].get('note', ''))
                    if ns.incr_url:
                        if norm_url(ns.incr_url) in used_urls:
                            print(f'FAIL 主线增量源 URL 此前已交过, 同一条源 URL 不得重复交稿: {ns.incr_url}')
                            return 1
                        incr = {'url': ns.incr_url, 'note': ns.incr_note}
                    elif ns.incr_shot:
                        if not Path(ns.incr_shot).exists():
                            print(f'FAIL 主线增量截图不存在: {ns.incr_shot}')
                            return 1
                        incr = {'shot': str(Path(ns.incr_shot).resolve()), 'note': ns.incr_note}
                    elif ns.incr_cut:
                        if not ns.incr_note.strip():
                            print('FAIL --incr-cut 须配 --incr-note 写明新算账/新步骤是什么')
                            return 1
                        if f'{ns.incr_cut}:{ns.incr_note}' in used_cuts:
                            print('FAIL 同一算账/步骤切口已交过')
                            return 1
                        incr = {'cut': ns.incr_cut, 'note': ns.incr_note}
                    else:
                        why = '已交满 3 条' if len(today_same) >= 3 else f'复用已发角度 [{cur_angle}]'
                        print(f"FAIL 今日主线 {why}, 须挂增量: --incr-url 新源 / --incr-shot 亲测或源码截图 / --incr-cut calc|steps + --incr-note")
                        return 1
            else:
                if len(today_same) >= max_big:
                    print(f'FAIL 同一大事件今日多角度已达上限 {max_big} 条')
                    return 1
                if ns.angle is None and not ns.followup:
                    remain = [a for a in VALID_ANGLES if a not in used_angles]
                    print(f"FAIL 近 72h 已交过同事件 ({same[0]['draft_id']} 角度={same[0].get('angle','news_cut')}); "
                          f"普通题勿重交! 若系大事件换角度连打, 必须显式传未用过的 --angle ({'/'.join(remain)}) 或 --followup")
                    return 1
                if ns.angle is not None and cur_angle in used_angles and not ns.followup:
                    remain = [a for a in VALID_ANGLES if a not in used_angles]
                    print(f"FAIL 同事件已发过 [{cur_angle}] 角度! 请换正交角度: {'/'.join(remain)}")
                    return 1
            # 同一事件换角度时, 检查是否与前几篇自我洗稿撞句(连续 ≥7 汉字相同直接打回)
            prev_same_texts = [Path(r['path']).read_text(encoding='utf-8').strip() for r in same if Path(r['path']).exists()]
            self_plag = lint_draft.check_plagiarism(body, prev_same_texts, max_contig=7, max_gram_ratio=0.25)
            if self_plag:
                print(f"FAIL 同事件新角度稿与前稿表述重复 ({self_plag[0]}), 请彻底换切口重写")
                return 1

        if meme_related:
            rel_texts = [Path(r['path']).read_text(encoding='utf-8').strip() for r in meme_related if Path(r['path']).exists()]
            rel_plag = lint_draft.check_plagiarism(body, rel_texts, max_contig=7, max_gram_ratio=0.25)
            if rel_plag:
                print(f"FAIL 热点段子与同题前稿表述重复 ({rel_plag[0]}), 包袱换新再交")
                return 1

        last3 = [Path(r['path']).read_text(encoding='utf-8').strip()
                 for r in active_rows if Path(r['path']).exists()][-3:]
        for prev in last3:
            if len(prev) >= 4 and len(body) >= 4 and prev[:4] == body[:4]:
                print(f'FAIL 开头前 4 字与近 3 稿撞车:「{body[:6]}」')
                return 1
        if last3:
            if last3[-1].endswith('...') and body.endswith('...'):
                print('FAIL 上一稿刚用过省略号拖尾, 本稿请换收尾方式')
                return 1
            tail_prev = last3[-1].splitlines()[-1]
            tail_cur = body.splitlines()[-1]
            if re.search(r'(估计|希望|不知道)', tail_prev) and re.search(r'(估计|希望|不知道)', tail_cur):
                print('FAIL 上一稿刚用过「估计/希望/不知道」收尾, 本稿请直接收刀勿套模板')
                return 1

        rec = {
            'draft_id': c['draft_id'],
            'path': p_abs,
            'nonce': c['nonce'],
            'event': c['event'],
            'mode': c.get('mode', 'news'),
            'angle': cur_angle,
            'urls': c['urls'],
            'claims': c['claims'],
            'entities': sorted(cur_ents),
            'hash': h,
            't': now,
            'ts': now_ts,
            'status': 'pending',
            'followup_note': ns.followup or '',
        }
        if incr:
            rec['incr'] = incr
        if main_ev is not None:
            rec['main'] = main_ev['event']
        rows.append(rec)
        atomic_write_jsonl(dl, rows)
        media_remind = '\n[提醒: 原帖含配图/视频, 发前留意检查他人水印或账号隐私信息]' if c.get('has_media') else ''
        print(f"PASS 已登记待交 {c['draft_id']} [angle={cur_angle}]。发出后立即执行 tools/ready.py --ack {p_abs} --nonce {c['nonce']}"
              f"{media_remind}\n----- 原样交这段 -----\n{body}")
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
