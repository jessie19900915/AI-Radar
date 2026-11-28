#!/usr/bin/env python3
"""爆点样本库 v3.12 (用户 2026-11-10 01:29 建库; 2026-11-26 v3.12「真实流量驱动」改造)

python3 sample_log.py collect [--budget 95]   # 拉各号 profile 首页(按需翻页), 新帖入库, 顺手填窗口内快照
python3 sample_log.py settle  [--budget 95]   # 用 status 接口补窗口内未填快照 (当前 > 本号 > 历史积压 late)
python3 sample_log.py tag     [--budget 95]   # DeepSeek 打标签 (最后跑, 不拖流量结算)
python3 sample_log.py report                  # 积压/覆盖率/近几轮吞吐 (只读)
python3 sample_log.py backfill-raw <raw14.jsonl>  # 把诊断时翻页拉到、库里缺的帖补入 (标 backfill)

每条命令跑满 --budget 秒(默认 95, 低于 agent shell 120s 前台上限)即落盘退出, 打印一行 JSON;
`"more": true` 表示还有活, 再跑一次同命令即断点续跑 (进度都在 samples.jsonl / sample_log_state.json)。

快照口径 (2h 一轮采集, 见 WINDOWS):
  snaps.v2h/v24h/v48h = 实际帖龄落在容差窗内的那次观测: at(实际响应时间, UTC) age_h views likes replies retweets bookmarks src
  接口缺的字段为 null, 不填 0。
  late_obs = 帖龄已超出所有未填窗口时补采的一次观测 (late=true), 不当同龄快照用。
  旧字段 first_seen/first_views/first_age_h/final_views/settled/last_views 原样保留, 新帖 final_views 记第一次帖龄≥24h 的观测并附 final_age_h。
并发: 网络请求在锁外; 落盘时 file_lock(state/samples.lock) 内重读最新库, 按 id 增量合并, 再 atomic_write_jsonl。
"""
import json, sys, time, subprocess, os, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import file_lock, atomic_write_jsonl, atomic_write_text

ACC = ['VeknQAQ', 'laopai1990', 'leo114119', 'YxzRainy', 'heydengai', 'ohayou792', 'xKaka1456', 'GKev1n', 'fankaishuoai', 'dotey', 'Lihuayu06', 'HiTw93', 'piazzzzzz', 'feishutoday', 'ScarletKc', 'xiangning0', 'shx7016', 'huang18825', 'Gorden_Sun', 'vista8', 'op7418', 'CuiMao', 'bozhou_ai', 'Lonely__MH', 'xueyu1125', 'lxfater', 'EianLu', 'UFO2002616', 'j4kcdq']
OWN = 'VeknQAQ'
# 容差窗 (小时): 采集任务每 2h 一轮, 任一帖在 [T, T+2) 帖龄内必有一轮经过; 两侧各留 ~0.5–1h 给调度抖动和单轮耗时。
WINDOWS = {'v2h': (1.5, 4.5, 2.0), 'v24h': (23.0, 27.0, 24.0), 'v48h': (47.0, 51.0, 48.0)}
KEEP_WINDOW_H = 48           # collect 只收 48h 内的新帖 (与旧版一致)
GAP_S = 1.2                  # 串行请求间隔 (11-26 实测 1.2s 串行 220 条 0 失败; -P5 并发被限流)
MAX_PAGES = 10               # 11-26 实测 fxtwitter profile 翻页约 10 页(~190 条) 到底, 每页约 20 条
BACKLOG_PER_RUN = 60         # 每次 settle 调用最多处理多少条历史积压 (只用当前快照做完后的剩余预算)
DEFAULT_BUDGET = 95.0
BREAKER = 4                  # 连续失败(限流/非 JSON)达到 N 次即本轮熔断落盘退出


def pb():
    return hardrules.playbook_dir()


def db_path():
    return Path(os.environ.get('VEKN_SAMPLES') or (pb() / 'samples.jsonl'))


def lock_path():
    return pb() / 'state' / 'samples.lock'


def state_path():
    return pb() / 'state' / 'sample_log_state.json'


def runs_path():
    return pb() / 'state' / 'sample_log_runs.jsonl'


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def ts(s):
    return dt.datetime.strptime(s, '%a %b %d %H:%M:%S %z %Y')


# ---------- 网络 (可 mock) ----------
class Net:
    """串行 + 间隔 + 退避 + 熔断. 每次返回 (json|None, 响应时刻 UTC datetime, 是否限流)."""
    def __init__(self, fetch=None, sleep=time.sleep, gap=GAP_S):
        self.fetch = fetch or self._curl
        self.sleep = sleep
        self.gap = gap
        self.req = 0
        self.ratelimited = 0
        self.fail_streak = 0
        self.broken = False
        self._last = 0.0

    @staticmethod
    def _curl(url):
        p = subprocess.run(['curl', '-s', '-m', '20', '-A', 'hark-agent/1.0', '-w', '\n%{http_code}', url],
                           capture_output=True, text=True)
        body, _, code = p.stdout.rpartition('\n')
        return body, code.strip()

    def get(self, url, tries=3):
        if self.broken:
            return None, utcnow(), False
        for i in range(tries):
            wait = self.gap - (time.time() - self._last)
            if wait > 0:
                self.sleep(wait)
            self.req += 1
            try:
                body, code = self.fetch(url)
            except Exception:
                body, code = '', '000'
            self._last = time.time()
            at = utcnow()
            limited = code in ('429', '503') or not (body or '').lstrip().startswith('{')
            if not limited:
                try:
                    j = json.loads(body)
                    if isinstance(j, dict) and j.get('code') in (429, 500, 502, 503, 504):
                        raise ValueError('rate/server')
                    self.fail_streak = 0
                    return j, at, False
                except Exception:
                    limited = True
            self.ratelimited += 1
            self.fail_streak += 1
            if self.fail_streak >= BREAKER:
                self.broken = True
                return None, at, True
            self.sleep(5 * (2 ** i))
        return None, utcnow(), True


# ---------- 库读写 ----------
def load(path=None):
    path = Path(path or db_path())
    rows = {}
    if path.exists():
        # 只按 \n 切行: 正文里的 \u2028 等字符会让 str.splitlines() 把一行 JSON 切断 (库里实有 19 行)
        for l in path.read_text(encoding='utf-8').split('\n'):
            if not l.strip():
                continue
            try:
                x = json.loads(l)
                rows[x['id']] = x
            except Exception:
                pass
    return rows


def _dist(obs, key):
    return abs((obs.get('age_h') or 0) - WINDOWS[key][2])


def merge_row(cur, upd):
    """把 upd(本进程观测结果) 合并进 cur(锁内重读的最新行). 不覆盖更新的数据, 不丢标签, 旧字段只补不改."""
    if cur is None:
        return dict(upd)
    out = dict(cur)
    # 首见字段: 永不覆盖
    for k in ('first_seen', 'first_views', 'first_age_h', 'author', 'created', 'text', 'media', 'quote', 'is_reply'):
        if k not in out and k in upd:
            out[k] = upd[k]
    if 'tags' not in out and upd.get('tags'):
        out['tags'] = upd['tags']
    # 同龄快照: 只补缺; 两边都有时保留更接近目标帖龄的那个
    sn = dict(out.get('snaps') or {})
    for k, o in (upd.get('snaps') or {}).items():
        if k not in sn or (_dist(o, k) < _dist(sn[k], k)):
            sn[k] = o
    if sn:
        out['snaps'] = sn
    if upd.get('late_obs') and not out.get('late_obs'):
        out['late_obs'] = upd['late_obs']
    # 最新观测: 时间更新的才覆盖
    lo, uo = out.get('obs_last'), upd.get('obs_last')
    if uo and (not lo or uo['at'] > lo['at']):
        out['obs_last'] = uo
        out['last_views'] = uo.get('views')
    # 旧口径 final_views: 已有值绝不改; 没有才补 (附帖龄与来源)
    if out.get('final_views') is None and upd.get('final_views') is not None:
        for k in ('final_views', 'final_age_h', 'final_src', 'settled'):
            if k in upd:
                out[k] = upd[k]
    if upd.get('gone') and not out.get('gone'):
        out['gone'] = upd['gone']
    if upd.get('backfill') and 'backfill' not in out and 'first_seen' not in cur:
        out['backfill'] = upd['backfill']
    return out


def commit(updates, new_order=None):
    """锁内重读 + 按 id 合并 + 原子写. updates: {id: row-fragment}. 返回写入行数."""
    if not updates:
        return 0
    with file_lock(lock_path()):
        d = load()
        for i, u in updates.items():
            d[i] = merge_row(d.get(i), u)
        atomic_write_jsonl(db_path(), list(d.values()))
    return len(updates)


def load_state():
    p = state_path()
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return {}


def save_state(st):
    with file_lock(lock_path()):
        cur = load_state()
        cur.update(st)
        atomic_write_text(state_path(), json.dumps(cur, ensure_ascii=False, indent=1))


def log_run(rec):
    p = runs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(lock_path()):
        with p.open('a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')


# ---------- 观测 ----------
def obs_from(s, at, src):
    """s: fxtwitter status 对象. 缺字段 → None (不填 0)."""
    created = ts(s['created_at']) if s.get('created_at') else None
    age = round((at - created).total_seconds() / 3600, 2) if created else None
    return {'at': at.isoformat(), 'age_h': age, 'views': s.get('views'), 'likes': s.get('likes'),
            'replies': s.get('replies'), 'retweets': s.get('reposts', s.get('retweets')),
            'bookmarks': s.get('bookmarks'), 'src': src}


def window_of(age):
    for k, (lo, hi, _) in WINDOWS.items():
        if age is not None and lo <= age <= hi:
            return k
    return None


def apply_obs(row, ob):
    """返回本条观测对 row 的增量片段 (snaps/late/final/obs_last)."""
    frag = {'obs_last': ob}
    k = window_of(ob['age_h'])
    sn = row.get('snaps') or {}
    if k and (k not in sn or _dist(ob, k) < _dist(sn[k], k)):
        frag['snaps'] = {k: ob}
    if row.get('final_views') is None and ob['age_h'] is not None and ob['age_h'] >= 24 and ob.get('views') is not None:
        frag.update(final_views=ob['views'], final_age_h=ob['age_h'], final_src=ob['src'], settled=ob['at'])
    return frag


def missing_targets(row, age):
    sn = row.get('snaps') or {}
    return [k for k, (lo, hi, _) in WINDOWS.items() if k not in sn and age > hi]


def new_row(s, at):
    m = (s.get('media') or {}).get('all') or []
    ob = obs_from(s, at, 'profile')
    r = dict(id=s['id'], author=s['author']['screen_name'], created=s['created_at'], text=(s.get('text') or '')[:600],
             media=[x.get('type') for x in m], quote=bool(s.get('quote')), is_reply=bool(s.get('replying_to')),
             first_seen=at.isoformat(), first_views=s.get('views'), first_age_h=round(ob['age_h'], 1),
             likes=s.get('likes'), replies=s.get('replies'), retweets=s.get('reposts', s.get('retweets')),
             bookmarks=s.get('bookmarks'), final_views=None)
    r.update(apply_obs(r, ob))
    return r


# ---------- collect ----------
def collect(budget=DEFAULT_BUDGET, net=None, accounts=None):
    t0 = time.time()
    net = net or Net()
    accounts = list(accounts or ACC)
    st = load_state()
    if 'deployed_at' not in st:
        save_state({'deployed_at': utcnow().isoformat()})
    cyc = st.get('collect_cycle') or {}
    now0 = utcnow()
    # 断点续跑: 上一轮 100 分钟内开始但没跑完, 接着跑剩下的号
    if not cyc or cyc.get('complete') or (now0 - dt.datetime.fromisoformat(cyc['started'])).total_seconds() > 100 * 60:
        cyc = {'started': now0.isoformat(), 'done': [], 'complete': False}
    last_ok = st.get('last_ok') or {}
    # 本号永远第一; 其余按上次成功采集时间从旧到新 (从没成功过的最先), 防止排在名单末尾的号被饿死
    todo = [a for a in sorted(accounts, key=lambda a: (a != OWN, last_ok.get(a, ''))) if a not in cyc['done']]
    stats = {'new': 0, 'pages': 0, 'snaps': {k: 0 for k in WINDOWS}, 'late': 0, 'final': 0, 'accounts': 0, 'acc_fail': []}
    for a in todo:
        if time.time() - t0 > budget or net.broken:
            break
        d = load()  # 只读快照, 用于判重和找本号待采快照
        mine = {i: x for i, x in d.items() if x.get('author', '').lower() == a.lower()}
        now = utcnow()
        cut_new = now - dt.timedelta(hours=KEEP_WINDOW_H)
        if a in last_ok:
            cut_new = max(cut_new, dt.datetime.fromisoformat(last_ok[a]) - dt.timedelta(minutes=30))
        # 本号待采(窗口内未填)快照的帖子创建时间
        due_created = []
        for x in mine.values():
            age = (now - ts(x['created'])).total_seconds() / 3600
            k = window_of(age)
            if k and k not in (x.get('snaps') or {}):
                due_created.append(ts(x['created']))
        updates, cur, ok, pages = {}, None, False, 0
        while pages < MAX_PAGES and time.time() - t0 <= budget:
            u = f'https://api.fxtwitter.com/2/profile/{a}/statuses?count=20' + (f'&cursor={cur}' if cur else '')
            j, at, lim = net.get(u)
            if j is None:
                break
            pages += 1
            stats['pages'] += 1
            rs = j.get('results') or []
            oldest = newest = None
            for s in rs:
                if not s.get('created_at') or (s.get('author') or {}).get('screen_name', '').lower() != a.lower() or s.get('replying_to'):
                    continue
                c = ts(s['created_at'])
                oldest = c if oldest is None or c < oldest else oldest
                newest = c if newest is None or c > newest else newest
                if s['id'] in d or s['id'] in updates:
                    base = dict(d.get(s['id']) or {}, **(updates.get(s['id']) or {}))
                    frag = apply_obs(base, obs_from(s, at, 'profile'))
                    if 'snaps' in frag:
                        for k in frag['snaps']:
                            stats['snaps'][k] += 1
                    if 'final_views' in frag:
                        stats['final'] += 1
                    updates[s['id']] = merge_row(updates.get(s['id']), dict(frag, id=s['id']))
                elif (at - c).total_seconds() <= KEEP_WINDOW_H * 3600:
                    updates[s['id']] = new_row(s, at)
                    stats['new'] += 1
                    for k in (updates[s['id']].get('snaps') or {}):
                        stats['snaps'][k] += 1
            ok = True
            cur = (j.get('cursor') or {}).get('bottom')
            if not rs or not cur or oldest is None:
                break
            # 翻页条件: ① 还没覆盖到上次成功采集之后的新帖; ② 下一页预计覆盖的时间段 [oldest-本页跨度, oldest)
            # 里待采快照 ≥2 条 (一页顶两次 status 才划算; 否则留给 settle 逐条 status)
            span = max((newest - oldest).total_seconds(), 1800) if newest else 3600
            nxt = sum(1 for c in due_created if oldest - dt.timedelta(seconds=span) <= c < oldest)
            if oldest > cut_new or nxt >= 2:
                continue
            break
        commit(updates)
        if ok:
            last_ok[a] = utcnow().isoformat()
            cyc['done'].append(a)
            stats['accounts'] += 1
        else:
            stats['acc_fail'].append(a)
            if not net.broken:
                cyc['done'].append(a)  # 单号失败不阻塞队列, 下一轮再来
        save_state({'last_ok': last_ok, 'collect_cycle': cyc})
    cyc['complete'] = all(a in cyc['done'] for a in accounts)
    save_state({'collect_cycle': cyc})
    rec = dict(cmd='collect', at=utcnow().isoformat(), elapsed=round(time.time() - t0, 1), req=net.req,
               ratelimited=net.ratelimited, breaker=net.broken, more=not cyc['complete'], **stats)
    log_run(rec)
    return rec


# ---------- settle ----------
def settle_queue(d, now):
    cur_q, back_q = [], []
    for x in d.values():
        try:
            c = ts(x['created'])
        except Exception:
            continue
        age = (now - c).total_seconds() / 3600
        if x.get('gone'):
            continue
        own = x.get('author', '').lower() == OWN.lower()
        sn = x.get('snaps') or {}
        k = window_of(age)
        if k and k not in sn:
            left = WINDOWS[k][1] - age  # 离窗口关闭还剩多久, 越少越急
            cur_q.append((0 if own else 1, left, x['id'], k))
            continue
        if age > WINDOWS['v24h'][1] and not x.get('late_obs') and missing_targets(x, age):
            # 历史积压: 帖龄已过所有未填窗口. 旧行已有 final_views 的不重复采 (省额度), 只补没有任何 ≥24h 观测的
            if x.get('final_views') is None:
                back_q.append((0 if own else 1, -c.timestamp(), x['id'], 'late'))
    cur_q.sort()
    back_q.sort()
    return cur_q, back_q


def settle(budget=DEFAULT_BUDGET, net=None, backlog_max=BACKLOG_PER_RUN, batch=20):
    t0 = time.time()
    net = net or Net()
    d = load()
    cur_q, back_q = settle_queue(d, utcnow())
    stats = {'due': len(cur_q), 'backlog': len(back_q), 'snaps': {k: 0 for k in WINDOWS}, 'late': 0,
             'final': 0, 'fail': 0, 'gone': 0, 'expired': 0}
    updates = {}
    done_back = 0
    queue = cur_q + back_q[:backlog_max]
    for n, (_, _, i, k) in enumerate(queue):
        if time.time() - t0 > budget or net.broken:
            break
        if k == 'late' and done_back >= backlog_max:
            continue
        j, at, lim = net.get(f'https://api.fxtwitter.com/2/status/{i}')
        s = (j or {}).get('status')
        if j is not None and not s:
            stats['gone'] += 1   # 删帖/不可见 (接口正常返回但无 status): 记 gone 时刻, 之后不再排队重试
            updates[i] = {'id': i, 'gone': at.isoformat()}
        elif s:
            row = dict(d[i], **(updates.get(i) or {}))
            ob = obs_from(s, at, 'status')
            frag = apply_obs(row, ob)
            if k == 'late' or 'snaps' not in frag:
                if k != 'late':
                    stats['expired'] += 1   # 请求排队期间刚好超窗: 不冒充同龄, 记 late
                miss = missing_targets(row, ob['age_h'] or 0)
                if miss:
                    frag['late_obs'] = dict(ob, late=True, **{'for': miss})
                    stats['late'] += 1
            for kk in (frag.get('snaps') or {}):
                stats['snaps'][kk] += 1
            if 'final_views' in frag:
                stats['final'] += 1
            updates[i] = dict(frag, id=i)
        else:
            stats['fail'] += 1
        if k == 'late':
            done_back += 1
        if len(updates) >= batch:
            commit(updates)
            updates = {}
    commit(updates)
    d2 = load()
    c2, b2 = settle_queue(d2, utcnow())
    rec = dict(cmd='settle', at=utcnow().isoformat(), elapsed=round(time.time() - t0, 1), req=net.req,
               ratelimited=net.ratelimited, breaker=net.broken, due_left=len(c2), backlog_left=len(b2),
               more=bool(c2) and not net.broken, **stats)
    log_run(rec)
    return rec


# ---------- tag ----------
def ds(prompt, sess='vekn-sample-tag', timeout=90):
    body = {"model": "deepseek-v4.1-flash", "stream": True, "thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": prompt}]}
    p = subprocess.run(['curl', '-sN', '-m', str(int(timeout)), 'https://opencode.ai/inference/go/openai/v1/chat/completions', '-H', 'Content-Type: application/json', '-H', 'x-opencode-session: ' + sess, '-A', 'hark-agent/1.0', '-d', json.dumps(body)], capture_output=True, text=True)
    o = []
    for l in p.stdout.splitlines():
        if l.startswith('data: ') and l[6:].strip() != '[DONE]':
            try:
                o.append(json.loads(l[6:])['choices'][0]['delta'].get('content') or '')
            except Exception:
                pass
    return ''.join(o)


TAG_PROMPT = ("给下面每条中文 AI 推文打标签, 每条输出一行 JSON, 不要别的文字: "
              '{"id":..., "topic": 题材(发布/灰测泄露/额度套餐钱/封号/白嫖福利/人物八卦/段子梗/教程干货/工具开源/行业资本/政策/对比测评/其他), '
              '"angle": 角度(复述/算账/读者处境/反差/怀疑猜测/二选一/联想先例/吐槽/安利/其他), '
              '"first_line": 第一行类型(人物+动作/读者痛点/数字/提问/情绪词/新闻标题/其他), "hook": 不超过12字说钩子}\n')


def tag(maxn=200, budget=DEFAULT_BUDGET, llm=None):
    """DeepSeek 打标签 (用户 11-10: 多让 DeepSeek 来). 每批 40 条一次调用, 与旧版同量; 模型调用在锁外, 每批锁内合并."""
    t0 = time.time()
    llm = llm or ds
    d = load()
    todo = sorted([x for x in d.values() if 'tags' not in x],
                  key=lambda x: (x.get('author') != OWN, -(ts(x['created']).timestamp())))[:maxn]
    n = 0
    for i in range(0, len(todo), 40):
        left = budget - (time.time() - t0)
        if left < 30:
            break
        b = todo[i:i + 40]
        lines = '\n'.join(json.dumps({'id': x['id'], 'text': x['text'][:300], 'media': x['media']}, ensure_ascii=False) for x in b)
        out = llm(TAG_PROMPT + lines, timeout=min(90, left - 5)) if llm is ds else llm(TAG_PROMPT + lines)
        ids = {x['id'] for x in b}
        upd = {}
        for l in (out or '').splitlines():
            l = l.strip().strip('`')
            if not l.startswith('{'):
                continue
            try:
                j = json.loads(l)
                if j.get('id') in ids:
                    upd[j['id']] = {'id': j['id'], 'tags': {k: j.get(k) for k in ('topic', 'angle', 'first_line', 'hook')}}
            except Exception:
                pass
        commit(upd)
        n += len(upd)
    left_n = sum(1 for x in load().values() if 'tags' not in x)
    rec = dict(cmd='tag', at=utcnow().isoformat(), elapsed=round(time.time() - t0, 1), tagged=n, untagged_left=left_n, more=left_n > 0 and n > 0)
    log_run(rec)
    return rec


# ---------- report / backfill ----------
def report(days=7):
    d = load()
    now = utcnow()
    cq, bq = settle_queue(d, now)
    cov = {}
    for k, (lo, hi, _) in WINDOWS.items():
        since = load_state().get('deployed_at', '9999')
        elig = [x for x in d.values() if x.get('first_seen', '') >= since and (now - ts(x['created'])).total_seconds() / 3600 > hi]
        own = [x for x in elig if x.get('author') == OWN]
        cov[k] = {'eligible': len(elig), 'filled': sum(1 for x in elig if k in (x.get('snaps') or {})),
                  'own_eligible': len(own), 'own_filled': sum(1 for x in own if k in (x.get('snaps') or {}))}
    runs = []
    if runs_path().exists():
        runs = [json.loads(l) for l in runs_path().read_text(encoding='utf-8').split('\n')[-13:] if l.strip()]
    return {'rows': len(d), 'due_now': len(cq), 'backlog_late': len(bq), 'untagged': sum(1 for x in d.values() if 'tags' not in x),
            'coverage_since_v312': cov, 'recent_runs': runs}


def backfill_raw(path):
    """导入诊断翻页数据里库缺的帖. 观测时间是那次拉取的开始时刻 (非逐条响应时刻), 标 first_seen_approx; 帖龄都远超窗口, 不进同龄快照."""
    d = load()
    ups = {}
    for l in Path(path).read_text(encoding='utf-8').split('\n'):
        try:
            x = json.loads(l)
        except Exception:
            continue
        if x['id'] in d or x['author'] not in ACC:
            continue
        c = dt.datetime.fromisoformat(x['ts'])
        try:
            at = dt.datetime.strptime(x.get('pulled', ''), '%a %Y-%m-%d %I:%M %p CST (UTC+08:00)').replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
        except ValueError:
            try:
                at = dt.datetime.fromisoformat(x.get('pulled', ''))
            except ValueError:
                continue
        age = round((at - c).total_seconds() / 3600, 1)
        ups[x['id']] = dict(id=x['id'], author=x['author'], created=c.astimezone(dt.timezone.utc).strftime('%a %b %d %H:%M:%S +0000 %Y'),
                            text=x.get('text', '')[:600], media=x.get('media') or [], quote=bool(x.get('quote')), is_reply=False,
                            first_seen=at.isoformat(), first_views=x.get('views'), first_age_h=age, first_seen_approx='pull_start',
                            likes=x.get('likes'), replies=x.get('replies'), retweets=x.get('retweets'), bookmarks=x.get('bookmarks'),
                            final_views=None, backfill='diag312_raw14')
    commit(ups)
    return {'backfilled': len(ups)}


def _arg(name, default):
    a = sys.argv
    return type(default)(a[a.index(name) + 1]) if name in a else default


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    b = _arg('--budget', DEFAULT_BUDGET)
    if cmd == 'collect':
        r = collect(budget=b)
    elif cmd == 'settle':
        r = settle(budget=b, backlog_max=_arg('--backlog', BACKLOG_PER_RUN))
    elif cmd == 'tag':
        r = tag(budget=b)
    elif cmd == 'report':
        r = report()
    elif cmd == 'backfill-raw':
        r = backfill_raw(sys.argv[2])
    else:
        print(__doc__)
        return 2
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
