#!/usr/bin/env python3
"""选题池受众偏好排序 (v3.12 P1, 2026-11-26). 只在 pool_feed.pop 的「同一 kind 内」给合格候选排序;
不碰三级瀑布 (news→story→meme)、不碰 prune (过期/禁题/已交题先被剔掉才轮到这里)、不改 score/raw_score/score_mult.

配置: x_playbook/audience_weights.json (独立文件, 可随时改/关)
  mode: off | shadow | on   默认 shadow: 照旧按 score 选, 只把「加权后会选谁」记到 state/pool_shadow.jsonl
  weights: 题材 → 倍数 (题材口径 = sample_log tag 的 topic 列表; 未知/其他 = 1.0)
受众分 = score × 题材倍数 × 钱包偏好(可选) —— 每次 pop 现算, 不写回, 不累乘, 幂等.
保护:
  ① 重大突发: doc_radar 一手异动 score ≥ BREAKING_MIN, 或 news 命中硬词且 score ≥ BREAKING_MIN → 永远排在加权候选前, 按原 score 排
  ② 硬科技: score_mult = NEWS_HARD_MULT (命中硬技术/争议/大事件词) 的 news, 题材倍数下限 1.0 (加权只能抬不能压)
  ③ 人物/行业/政策类: 正文有读者影响信号 (价格/额度/订阅/产品改动/封号) → 不降权; 没有 → 用配置里的 <1 倍数
  ④ 最近 2 篇已交付常规稿都不是钱包/额度/体验/避坑/福利题 → 这类候选再 ×wallet_nudge (同级排序偏好, 不拦截, 不凑数)
命令: python3 audience_rank.py compare [--pool <jsonl>]   # 离线: 每个 kind 加权前后排序对比
"""
import json, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import file_lock

DEFAULT = {
    'mode': 'shadow',
    'weights': {'额度套餐钱': 1.35, '封号': 1.25, '白嫖福利': 1.25, '对比测评': 1.20, '工具开源': 1.10,
                '灰测泄露': 1.00, '发布': 1.00, '段子梗': 1.00, '教程干货': 1.00, '政策': 1.00,
                '人物八卦': 0.85, '行业资本': 0.75, '其他': 1.00, '未知': 1.00},
    'wallet_topics': ['额度套餐钱', '封号', '白嫖福利', '对比测评'],
    'wallet_nudge': 1.10,
    'breaking_min': 20000,
    'note': '初始实验权重 (用户 2026-11-26 v3.12 第四节), 待 P0 同龄基线冻结后 7 天试运行验证; 试运行期间不自动改',
}

# 题材规则 (与 sample_log tag 的 topic 列表同名). 先中先得: 钱包类优先, 这样人物/行业新闻里有真实用户影响的会落到钱包类.
RULES = [
    ('额度套餐钱', r'额度|配额|限额|用量|\bquota|rate[\s-]?limit|usage\s+limit|套餐|订阅|月费|年费|涨价|降价|定价|计费|扣费|\bpric(?:e|ing)|\bbilling|\bcredits?\b|积分|\$\s?\d|\d+\s*(?:美元|刀|块|元)|\bper\s+month|/mo\b'),
    ('封号', r'封号|封禁|秒封|被封|风控|\bbann?ed\b|\bsuspend\w*|\bterminated\b'),
    ('白嫖福利', r'免费|白嫖|羊毛|薅|赠送|送\s*\d|优惠|折扣|\bfree\b|\btrial\b|\bdiscount|\bpromo'),
    ('对比测评', r'对比|测评|评测|实测|跑分|上手|体验|降智|\bvs\.?\b|\bbenchmark|\barena\b|榜单|排行|比.{0,4}(?:强|快|便宜|省)'),
    ('工具开源', r'开源|\bopen[\s-]?sourc\w*|github\.com|\brepo\b|\bmcp\b|\bcli\b|插件|\bplugin|\bextension\b|权重'),
    ('灰测泄露', r'灰测|灰度|泄露|内测|\bleak\w*|spotted|曝光|\bteas\w*'),
    ('发布', r'发布|上线|推出|官宣|\blaunch\w*|\breleas\w*|\bannounc\w*|\bintroduc\w*|now\s+available|新模型'),
    ('行业资本', r'融资|估值|\bipo\b|上市|收购|并购|市值|股价|营收|财报|亏损|裁员|\bvaluation|\bfunding|\bacquir\w*|\brevenue|\blayoffs?\b|\braise[sd]?\b'),
    ('人物八卦', r'离职|跳槽|加入|辞职|复职|回怼|采访|创始人|\bceo\b|老黄|黄仁勋|奥特曼|\baltman|马斯克|老马|\bmusk|\bdario|\bjensen|哈萨比斯|\bhassabis|\bkarpathy'),
    ('政策', r'监管|法案|政府|白宫|欧盟|\bregulat\w*|\bcongress|\bsenate|\bbill\b'),
]
RULES_C = [(t, re.compile(p, re.I)) for t, p in RULES]
USER_IMPACT = re.compile(r'额度|订阅|涨价|降价|价格|免费|封号|会员|账号|下架|停用|关停|限流|计费|扣费|\bpric(?:e|ing)\b|\bquota|\brate[\s-]?limit', re.I)


def cfg_path():
    return hardrules.playbook_dir() / 'audience_weights.json'


def load_cfg():
    c = json.loads(json.dumps(DEFAULT))
    p = cfg_path()
    if p.exists():
        try:
            u = json.loads(p.read_text(encoding='utf-8'))
            c.update({k: v for k, v in u.items() if k != 'weights'})
            c['weights'].update(u.get('weights') or {})
        except Exception:
            c['mode'] = 'shadow'   # 配置坏了: 退回只记录, 不影响选稿
    if c.get('mode') not in ('off', 'shadow', 'on'):
        c['mode'] = 'shadow'
    return c


def text_of(r):
    return ' '.join(str(r.get(k) or '') for k in ('title', 'source_text', 'sub', 'tip'))


def topic_of(r):
    if r.get('aud_topic_hint'):
        return r['aud_topic_hint']
    if r.get('kind') == 'story':
        return '其他'          # 真人故事: 1.0
    t = text_of(r)
    for name, rx in RULES_C:
        if rx.search(t):
            return name
    return '段子梗' if r.get('kind') == 'meme' else '未知'


def is_breaking(r, c):
    s = float(r.get('score') or 0)
    if s < float(c.get('breaking_min', 20000)):
        return False
    return r.get('src') == 'doc_radar' or 'doc_radar' in (r.get('sub') or '') or bool(hardrules.hard_word_hit(text_of(r)))


def weight_of(r, c, topic=None):
    topic = topic or topic_of(r)
    w = float(c['weights'].get(topic, c['weights'].get('未知', 1.0)))
    hard = False
    try:
        import pool_feed
        hard = r.get('kind') == 'news' and float(r.get('score_mult') or 1) >= pool_feed.NEWS_HARD_MULT
    except Exception:
        pass
    head = f"{r.get('title') or ''} {(r.get('source_text') or '')[:300]}"   # 只看标题+正文开头, 避开页面尾部 Subscribe 之类噪声
    if w < 1 and (hard or USER_IMPACT.search(head)):
        w = 1.0
    return w


def recent_wallet_gap(c, n=2):
    """最近 n 篇已交付常规稿 (c34 的 d_ 稿, 不含大 V 预警) 都不是钱包类 → True."""
    try:
        import post_track
        rows = [d for d in post_track.deliveries() if d.get('status') == 'delivered' and str(d.get('draft_id', '')).startswith('d_')]
    except Exception:
        return False
    rows = sorted(rows, key=lambda d: float(d.get('ts') or 0))[-n:]
    if len(rows) < n:
        return False
    for d in rows:
        fake = {'kind': 'news', 'title': d.get('event', ''), 'source_text': ' '.join(d.get('claims') or [])}
        if topic_of(fake) in c['wallet_topics']:
            return False
    return True


def rank(cands, c=None, wallet_gap=None):
    """返回 [(row, info)] 按受众键降序. info 含 topic / weight / aud_score / breaking. 不改 row."""
    c = c or load_cfg()
    gap = recent_wallet_gap(c) if wallet_gap is None else wallet_gap
    out = []
    for r in cands:
        t = topic_of(r)
        w = weight_of(r, c, t)
        nudge = float(c.get('wallet_nudge', 1.0)) if (gap and t in c['wallet_topics']) else 1.0
        s = float(r.get('score') or 0)
        b = is_breaking(r, c)
        out.append((r, {'topic': t, 'weight': w, 'nudge': nudge, 'score': s, 'aud_score': round(s * w * nudge, 2), 'breaking': b}))
    out.sort(key=lambda x: (x[1]['breaking'], x[1]['score'] if x[1]['breaking'] else x[1]['aud_score']), reverse=True)
    return out


def choose(cands, kind, c=None, log=True):
    """pool_feed.pop 调用. 原规则 pick = max(score). shadow: 返回原 pick, 记录加权 pick; on: 返回加权 pick; off: 原 pick."""
    base = max(cands, key=lambda r: float(r.get('score') or 0))
    c = c or load_cfg()
    if c['mode'] == 'off':
        return base
    try:
        rk = rank(cands, c)
    except Exception:
        return base          # 异常一律回退原规则
    pick = rk[0][0] if c['mode'] == 'on' else base
    if log:
        try:
            info = {id(r): i for r, i in rk}
            rec = {'t': time.strftime('%Y-%m-%d %H:%M', time.gmtime(time.time() + 8 * 3600)), 'mode': c['mode'], 'kind': kind,
                   'picked': pick.get('id'), 'picked_topic': info[id(pick)]['topic'], 'picked_score': info[id(pick)]['score'],
                   'picked_aud': info[id(pick)]['aud_score'],
                   'base_pick': base.get('id'), 'aud_pick': rk[0][0].get('id'), 'aud_pick_topic': rk[0][1]['topic'],
                   'same': base is rk[0][0],
                   'top5': [{'id': r.get('id'), 'title': (r.get('title') or '')[:40], **i} for r, i in rk[:5]]}
            lp = hardrules.playbook_dir() / 'state' / 'pool_shadow.jsonl'
            with file_lock(lp.with_suffix('.lock')):
                with lp.open('a', encoding='utf-8') as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception:
            pass
    return pick


def compare(pool=None):
    import pool_feed
    rows = pool_feed.prune(pool_feed.load_pool(pool or pool_feed.pool_path()))
    c = load_cfg()
    rep = {}
    for k in pool_feed.KIND_ORDER:
        cands = [r for r in rows if r.get('kind') == k and not r.get('used')]
        if not cands:
            continue
        before = sorted(cands, key=lambda r: -float(r.get('score') or 0))
        after = rank(cands, c)
        pos = {r['id']: i for i, r in enumerate(before)}
        rep[k] = {'n': len(cands), 'base_top': before[0].get('title', '')[:50], 'aud_top': after[0][0].get('title', '')[:50],
                  'rows': [{'title': (r.get('title') or '')[:50], 'before': pos[r['id']] + 1, 'after': j + 1, **i,
                            'hard': float(r.get('score_mult') or 1) > 1} for j, (r, i) in enumerate(after)]}
    return rep


if __name__ == '__main__':
    a = sys.argv[1:]
    if a and a[0] == 'compare':
        print(json.dumps(compare(a[a.index('--pool') + 1] if '--pool' in a else None), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
