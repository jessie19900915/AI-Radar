#!/usr/bin/env python3
"""共享题材预备池 (2026-11-25 14:18 用户拍板提速): 定时出稿 run 先从池里弹熟料, 不再每轮现扫雷达.
用法:
  python3 tools/pool_feed.py feed                      # 并发跑 scan12 / doc_radar / meme_radar(story+meme), 候选入池 (目标 <=90s)
  python3 tools/pool_feed.py pop [--kind news|story|meme]  # 按 news -> story -> meme、同 kind 内 score 最高弹 1 条未用熟料 (JSON), 并标记 used; 池空打印 POOL_EMPTY
  python3 tools/pool_feed.py stats                     # 每 kind 未用条数 (JSON)
池文件: x_playbook/state/topic_pool.jsonl (fcntl 锁 topic_pool.lock); 旧 x_playbook/topic_pool.json 属 topic_pool.py, 与本池无关.
淘汰: news >20h / story >72h / meme >48h (按原帖时间, 无则按入池时间), 已交过 (deliveries.jsonl / ledger_1114.md 的 url), 命中 topic_block.txt 禁词.
story 入池门槛 (用户 2026-11-25 14:23): V2EX 只收 AI 强相关 + 回复>=30; 必须有张力 (① 立 Flag 光速打脸反转 ② 大额账单/删库/充完高价订阅秒封 ③ 离谱奇观),
买号被风控、配环境报错、求助帖等日常琐事不入池. 池里未用熟料 >=6 条时跳过大模型步骤 (配图识读、DeepSeek 张力复核) 省额度.
"""
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import atomic_write_jsonl, file_lock

KIND_ORDER = ('news', 'story', 'meme')
MAX_AGE_H = {'news': 20, 'story': 72, 'meme': 48}
LLM_SKIP_AT = 6
FEED_BUDGET_S = 85
ENRICH_TOP = {'news': 14, 'story': 10, 'meme': 10}
# 上游一手异动分值 16:33 起由 doc_radar 分级定分 (SCORE_TOP=25000 / 小厂 OpenRouter 1000 / 论坛动态 <=15000), 本文件不再统一给 20000
# ---- news 防水三层 (2026-11-25 16:33 用户拍板第四轮) ----
NEWS_HARD_MULT = 1.5   # 排序层: 命中硬技术信号/争议词/大事件词
NEWS_SOFT_MULT = 1.0   # 排序层: 都不中 (16:52 封版取消 ×0.3, 只两档)
NEWS_REVIEW_MAX = 20   # 复核层: 每轮最多送 DeepSeek 的 news 条数 (实测 23 条约 60s, 压到 20 条守 85s 总时限)

# ---- story 张力门槛 (B) ----
REVERSAL = re.compile(r'(?i)\b(quit|quits|resign(?:ed)?|fired|laid\s+off|rehired|came\s+back|returned|reinstated|regret\w*|aged\s+poorly|backfir\w*|u-?turn)\b|裸辞|离职|复职|打脸|反转|立\s*flag|回旋镖|后悔')
DELETE_DISASTER = re.compile(r'(?i)deleted?\s+(?:the\s+)?(?:prod\w*|database|db|repo)|drop(?:ped)?\s+(?:the\s+)?(?:prod\w*|table|database)|wiped|rm\s+-rf|删库|清空了?数据库|生产库')
BAN = re.compile(r'(?i)\b(banned|suspended|terminated)\b|封号|秒封|被封')
PAID = re.compile(r'(?i)\b(subscri\w+|paid|annual|pro\s+plan|max\s+plan|ultra)\b|订阅|年费|年付|会员|充值|充了|充完')
SPECTACLE = re.compile(r'(?i)\b\d{1,3}[\s-]*(?:years?|decades?)\b.{0,60}\b(proof|theorem|problem|solv\w*|research|work)\b|\b(proof|theorem|conjecture)\b.{0,60}\b(claude|gpt|gemini|ai)\b|\d{1,2}\s*年.{0,20}(证明|定理|难题|心血)|截胡|world\s+record|first\s+ever|saved\s+my\s+(?:life|dad|mom|father|mother)|\bdiagnos\w*|\bcancer\b')
TRIVIA = re.compile(r'(?i)风控|限制登录|买号|海鲜市场|报错|配环境|环境配置|求助|请问|求推荐|有没有大佬|\bhow\s+do\s+i\b|\bhelp\s+me\b|\binstall(?:ing|ation)?\s+error\b')
MONEY = re.compile(r'(?i)\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b|(\d[\d,]*(?:\.\d+)?)\s*(万|千)?\s*(元|块|rmb|刀|美元|美金|usd)|¥\s?(\d[\d,]*)')
ACCOUNT_TRIVIA = re.compile(r'买号|海鲜市场|风控|限制登录|接码|虚拟号')
# 2026-11-25 14:50 补齐 (外部审查): 删代码库 / 职场交工牌·裁员反杀 / 温情急诊助残; 买号风控·配环境报错·求助帖仍 KILL
AI_TERM = re.compile(r'(?i)\b(ai|llm|gpt|chatgpt|claude|gemini|cursor|codex|copilot|agent|replit|devin|grok|deepseek)\b|大模型|模型')
CODEBASE_WIPE = re.compile(r'(?i)\b(deleted|wiped|erased|nuked|rm\s+-rf)\b.{0,40}\b(codebase|code\s*base|files|directory|director(?:y|ies)|folder|home\s+dir\w*|repo\w*|project)\b'
                           r'|\b(codebase|files|directory|repo)\b.{0,30}\b(deleted|wiped|gone)\b|rm\s+-rf|删(?:了|光|掉)?(?:我)?(?:整个)?(?:代码库|仓库|项目|目录|硬盘)')
WORK_REVENGE = re.compile(r'(?i)\b(badge|board|ceo)\b.{0,60}\b(fired|ousted|rehired|quit|resign\w*|laid\s+off|walked\s+out|back)\b'
                          r'|\b(fired|ousted|rehired|quit|laid\s+off)\b.{0,60}\b(badge|board|ceo)\b'
                          r'|\boffer\b.{0,40}\b(rescind\w*|revok\w*|pulled|withdr\w*|counter\w*|doubled)\b'
                          r'|\bback\s+as\s+(?:the\s+)?(?:ceo|boss|cto)\b|\breturn(?:s|ed)?\s+(?:to|as)\b.{0,40}\b(?:ceo|company|nvidia|openai|apple|google|meta)\b|\bcomeback\b|\breinstat\w*'
                          r'|交工牌|收回\s*offer|毁\s*offer|裁员.{0,12}(反杀|回聘|返聘|求我回)|反杀|返聘|回聘|被裁.{0,12}(反手|转身|第二天)')
WARM = re.compile(r'(?i)\b(hospital|ER|emergency\s+room|blind|deaf|grandpa|grandma|grandfather|grandmother)\b|急诊|住院|盲人|视障|聋|听障|爷爷|奶奶|外婆|外公')


def _big_money(text):
    for m in MONEY.finditer(text or ''):
        try:
            if m.group(1):
                v = float(m.group(1).replace(',', '')) * {'k': 1e3, 'm': 1e6}.get((m.group(2) or '').lower(), 1)
                if v >= 500:
                    return True
            elif m.group(3):
                v = float(m.group(3).replace(',', '')) * {'万': 1e4, '千': 1e3}.get(m.group(4) or '', 1)
                if v >= (500 if m.group(5).lower() in ('刀', '美元', '美金', 'usd') else 3000):
                    return True
            elif m.group(6) and float(m.group(6).replace(',', '')) >= 3000:
                return True
        except ValueError:
            pass
    return False


def story_tension(text):
    """返回 'reversal' | 'disaster' | 'spectacle' | '' (空 = 日常琐事/无张力, 不入池)."""
    t = text or ''
    disaster = bool(DELETE_DISASTER.search(t)) or (_big_money(t) and bool(re.search(r'(?i)bill|invoice|charged|账单|扣费|扣了|烧了|token|api', t))) \
        or (bool(BAN.search(t)) and bool(PAID.search(t)) and (bool(MONEY.search(t)) or bool(re.search(r'高价|年费|年付|(?i:max|ultra|pro)', t))))
    # 删库/删代码库惨案; 但同帖带「配环境/报错/求助」仍按琐事 KILL (删除类不豁免琐事门槛)
    wipe_only = (bool(CODEBASE_WIPE.search(t)) and bool(AI_TERM.search(t))) or (bool(DELETE_DISASTER.search(t)) and not _big_money(t))
    disaster = disaster or wipe_only
    reversal = bool(REVERSAL.search(t)) or bool(WORK_REVENGE.search(t))
    warm = bool(WARM.search(t)) and bool(AI_TERM.search(t))  # 温情急诊/助残归奇观, 但不豁免求助帖
    kind = 'reversal' if reversal else ('disaster' if disaster else ('spectacle' if (SPECTACLE.search(t) or warm) else ''))
    if ACCOUNT_TRIVIA.search(t) and not re.search(r'复职|打脸|反转|rehired|reinstated', t):
        return ''  # 买号被风控/限制登录 = 日常琐事 (用户 14:23 反例)
    if kind and TRIVIA.search(t) and (kind != 'disaster' or wipe_only) and not SPECTACLE.search(t) and not re.search(r'复职|打脸|反转|rehired|reinstated|反杀', t):
        return ''
    return kind


# ---- 路径与工具 ----
def pool_path():
    return hardrules.playbook_dir() / 'state' / 'topic_pool.jsonl'


def norm_url(u):
    u = (u or '').strip()
    m = re.search(r'(?:x|twitter|fxtwitter|vxtwitter)\.com/(?:[^/]+|i/web|i)/status(?:es)?/(\d+)', u, re.I)
    if m:
        return f'xid:{m.group(1)}'
    u = re.sub(r'^https?://', '', u, flags=re.I).lower()
    u = re.sub(r'^(www|old|m)\.', '', u)
    return re.sub(r'[?#].*$', '', u).rstrip('/')


def item_id(url):
    return hashlib.sha1(norm_url(url).encode('utf-8')).hexdigest()[:16]


def load_pool(path):
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for l in p.read_text(encoding='utf-8').splitlines():
        try:
            rows.append(json.loads(l))
        except ValueError:
            pass
    return rows


def delivered_keys(pb=None):
    pb = Path(pb) if pb else hardrules.playbook_dir()
    keys = set()
    dl = pb / 'state' / 'deliveries.jsonl'
    if dl.exists():
        for l in dl.read_text(encoding='utf-8').splitlines():
            try:
                for u in json.loads(l).get('urls') or []:
                    keys.add(norm_url(u))
            except ValueError:
                pass
    lg = pb / 'ledger_1114.md'
    if lg.exists():
        for u in re.findall(r'https?://[^\s|]+', lg.read_text(encoding='utf-8')):
            keys.add(norm_url(u))
    return keys


def block_words(pb=None):
    pb = Path(pb) if pb else hardrules.playbook_dir()
    bp = pb / 'topic_block.txt'
    out = []
    if bp.exists():
        for bl in bp.read_text(encoding='utf-8').splitlines():
            if not bl.strip() or bl.lstrip().startswith('#') or ('|' in bl and '已交' in bl):
                continue
            kw = bl.split('|')[0].replace('关键词', '').strip()
            if len(kw) >= 2:
                out.append(kw.lower())
    return out


def _age_h(row, now):
    base = row.get('created_at') or row.get('seen_at') or now
    return (now - float(base)) / 3600.0


def prune(rows, now=None, delivered=None, blocks=None):
    """去掉过期 / 已交过 / 命中禁词的条目; 未过期的已用条目保留做去重."""
    now = time.time() if now is None else now
    delivered = delivered_keys() if delivered is None else delivered
    blocks = block_words() if blocks is None else blocks
    keep = []
    for r in rows:
        if r.get('kind') not in MAX_AGE_H or _age_h(r, now) > MAX_AGE_H[r['kind']]:
            continue
        if not r.get('used') and norm_url(r.get('url')) in delivered:
            continue
        hay = f"{r.get('title','')} {r.get('source_text','')}".lower()
        if not r.get('used') and any(b in hay for b in blocks):
            continue
        keep.append(r)
    return keep


def unused_counts(rows):
    return {k: sum(1 for r in rows if r.get('kind') == k and not r.get('used')) for k in KIND_ORDER}


def pop(path=None, kind=None, now=None, mark_seen=True):
    path = Path(path) if path else pool_path()
    with file_lock(path.with_suffix('.lock')):
        rows = prune(load_pool(path), now=now)
        order = (kind,) if kind else KIND_ORDER
        pick = None
        for k in order:
            cands = [r for r in rows if r.get('kind') == k and not r.get('used')]
            if cands:
                # v3.12: 同 kind 合格候选的受众偏好排序 (audience_weights.json, 默认 shadow 只记录不改选择); 异常回退原规则
                try:
                    import audience_rank
                    pick = audience_rank.choose(cands, k)
                except Exception:
                    pick = max(cands, key=lambda r: float(r.get('score') or 0))
                break
        if pick is not None:
            pick['used'] = True
            pick['used_at'] = time.time() if now is None else now
        atomic_write_jsonl(path, rows)
    if pick is not None and mark_seen and pick.get('radar_uid'):
        sp = hardrules.playbook_dir() / 'state' / 'meme_seen.txt'
        with file_lock(sp.with_suffix('.lock')):
            cur = sp.read_text(encoding='utf-8').split() if sp.exists() else []
            if pick['radar_uid'] not in cur:
                cur.append(pick['radar_uid'])
                sp.write_text('\n'.join(cur[-2000:]) + '\n', encoding='utf-8')
    return pick


def merge(path, new_rows, now=None):
    """按 id 去重并写回, 返回 (新增条数, 合并后池)."""
    path = Path(path)
    with file_lock(path.with_suffix('.lock')):
        rows = prune(load_pool(path), now=now)
        have = {r['id'] for r in rows}
        added = 0
        for r in new_rows:
            if r['id'] in have:
                continue
            rows.append(r)
            have.add(r['id'])
            added += 1
        atomic_write_jsonl(path, rows)
    return added, rows


# ---- 采集 ----
def _bg(fn, *a, **kw):
    box = {}

    def run():
        try:
            box['v'] = fn(*a, **kw)
        except Exception as e:  # noqa: BLE001
            box['e'] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


SCAN_LINE = re.compile(r'^\s*([\d.]+)/h\s+(\d+)\s+([\d.]+)h\s+(\[[^\]]+\])\s+@(\w+)\s+(https://x\.com/\S+)\s+\|\s?(.*)$')


def collect_scan12(now):
    p = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / 'scan12.py')],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=70)
    out = []
    for l in p.stdout.splitlines():
        m = SCAN_LINE.match(l)
        if not m:
            continue
        txt, _, q = m.group(7).partition(' || Q:')
        out.append({'kind': 'news', 'sub': m.group(4), 'url': m.group(6), 'author': '@' + m.group(5),
                    'title': txt.strip(), 'source_text': txt.strip() + (f'\n[引用]: {q.strip()}' if q else ''),
                    'score': float(m.group(1)), 'created_at': now - float(m.group(3)) * 3600})
    if 'SOURCE_ERR' in p.stdout:
        out.append({'_err': p.stdout.strip()[:200]})
    return out


def collect_doc():
    import doc_radar
    out = []
    for s in doc_radar.scan_signals():
        txt, _, url = s.rpartition(' | ')
        m = re.match(r'\[([^\]]+)\]\s*(.*)', txt)
        out.append({'kind': 'news', 'sub': f"[{m.group(1)}]" if m else '[doc_radar]', 'url': url.strip(),
                    'author': (m.group(1) if m else 'doc_radar'), 'title': (m.group(2) if m else txt).strip(),
                    'source_text': txt.strip(), 'score': float(doc_radar.signal_score(s)), 'created_at': None, 'src': 'doc_radar'})
    return out


def collect_meme():
    import meme_radar
    sp = hardrules.playbook_dir() / 'state' / 'meme_seen.txt'
    seen = set(sp.read_text(encoding='utf-8').split()) if sp.exists() else set()
    out = []
    for sc, cat, uid, src, txt, link, m_url, tip in meme_radar.collect_viral(seen, kind='all'):
        if not link:
            continue
        kind = 'story' if cat == 'story' else 'meme'
        if uid.startswith('v2_'):  # (A) V2EX 只收 AI 强相关 + 回复 >= 30 (radar 里 score = 回复数 * 10)
            if sc < meme_radar.V2EX_MIN_REPLIES * 10 or not meme_radar.V2EX_AI_KW.search(txt):
                continue
        row = {'kind': kind, 'sub': cat, 'url': link, 'author': src, 'title': txt.split(' || ')[0][:160],
               'source_text': txt, 'score': float(sc), 'created_at': None, 'media_url': m_url, 'tip': tip, 'radar_uid': uid}
        if kind == 'story':
            row['tension'] = story_tension(txt)
            if not row['tension']:
                continue  # (B) 日常琐事不入池
            row['score'] *= 1.5 if row['tension'] in ('reversal', 'disaster') else 1.2
        out.append(row)
    return out


# ---- 2026-11-30 倩文复盘加: Claude Code / Codex 的 GitHub issue 热帖 (用户维权、额度、计费的一手源) ----
GH_REPOS = ('anthropics/claude-code', 'openai/codex')
GH_MIN_HEAT = 6    # 赞 + 评论 >= 6 才收 (只收读者钱包/账号相关的标题, 普通 bug 不收)
GH_IMPACT = re.compile(r'(?i)usage|quota|rate.?limit|limit|billing|bill|charg|credit|token|cost|price|pricing|plan\b|subscription|banned|ban\b|suspend|refus|nerf|dumb|degrad|worse|retire|deprecat|downgrad|lobotom|weekly|5.?hour|cap\b')


def collect_github():
    import urllib.request, urllib.parse
    created = time.strftime('%Y-%m-%d', time.gmtime(time.time() - 10 * 86400))
    updated = time.strftime('%Y-%m-%d', time.gmtime(time.time() - 48 * 3600))
    tok = os.environ.get('GITHUB_TOKEN')
    out = []
    for repo in GH_REPOS:
        q = urllib.parse.quote(f'repo:{repo} is:issue created:>={created} updated:>={updated}')
        req = urllib.request.Request(f'https://api.github.com/search/issues?q={q}&sort=comments&order=desc&per_page=40',
                                     headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'hotpool',
                                              **({'Authorization': 'Bearer ' + tok} if tok else {})})
        try:
            items = json.load(urllib.request.urlopen(req, timeout=20)).get('items', [])
        except Exception as e:  # noqa: BLE001
            out.append({'_err': f'{repo}: {e!r}'[:120]})
            continue
        for it in items:
            heat = int((it.get('reactions') or {}).get('total_count') or 0) + int(it.get('comments') or 0)
            title = (it.get('title') or '').strip()
            if heat < GH_MIN_HEAT or not GH_IMPACT.search(title):
                continue
            out.append({'kind': 'news', 'sub': '[GitHub热帖]', 'url': it['html_url'], 'author': repo,
                        'title': f"{title} (赞+评论 {heat})", 'source_text': f"{title}\n{(it.get('body') or '')[:600]}",
                        'score': float(min(15000, heat * 400)), 'created_at': None, 'src': 'github'})
    return out


AI_TOPIC = re.compile(r'(?i)\b(AI|AGI|LLM|GPT|OpenAI|ChatGPT|Codex|Sora|Anthropic|Claude|Opus|Sonnet|Gemini|Antigravity|DeepMind|Grok|xAI|DeepSeek|Qwen|Kimi|GLM|MiniMax|Zhipu|Arena|Cursor|Nvidia|GPU|token|agent|model|prompt|quota|vibe)\b|模型|大模型|额度|封号|订阅|智能|算力|提示词|智谱|月之暗面|通义')

# 2026-12-13 Qianwen 加的高质量论坛: Linux DO 日榜 (RSS, 只收 24 小时内、和 AI 有关的)
FORUM_NOISE = re.compile(r'公益站|中转|渠道|拼车|出售|收购|dddd|破甲|涩')
FORUM_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'


def collect_forums():
    import urllib.request, html as _html
    from email.utils import parsedate_to_datetime
    out = []
    for url, sub in (('https://linux.do/top.rss?period=daily', '[Linux DO 日榜]'),):
        try:
            # urllib 会被 Cloudflare 拦 (403), curl 能过
            for _try in range(3):
                xml = subprocess.run(['curl', '-s', '-m', '20', '-A', FORUM_UA, url], capture_output=True, timeout=30).stdout.decode('utf-8', 'replace')
                if '<rss' in xml[:500]:
                    break
                time.sleep(5)
            if '<rss' not in xml[:500]:
                raise RuntimeError('不是 RSS (可能被 Cloudflare 拦了)')
        except Exception as e:  # noqa: BLE001
            out.append({'_err': f'{sub}: {e!r}'[:120]})
            continue
        items = re.findall(r'<item>(.*?)</item>', xml, re.S)
        for rank, it in enumerate(items, 1):
            def tag(name):
                m = re.search(rf'<{name}>(.*?)</{name}>', it, re.S)
                v = m.group(1) if m else ''
                v = re.sub(r'^<!\[CDATA\[|\]\]>$', '', v.strip())
                return _html.unescape(v).strip()
            title, link = tag('title'), tag('link')
            try:
                age = time.time() - parsedate_to_datetime(tag('pubDate')).timestamp()
            except Exception:  # noqa: BLE001
                continue
            if not link or age > 24 * 3600:
                continue
            body = re.sub(r'<[^>]+>', ' ', tag('description'))
            body = re.sub(r'\s+', ' ', body)[:600]
            if not AI_TOPIC.search(title) or FORUM_NOISE.search(title):
                continue
            out.append({'kind': 'news', 'sub': sub, 'url': link, 'author': 'linux.do',
                        'title': f'{title} (日榜第 {rank})', 'source_text': f'{title}\n{body}',
                        'score': float(max(2000, 9000 - rank * 250)), 'created_at': None, 'src': 'forum'})
    return out



def noise_gate(r):
    """2026-11-30: 拦和 AI 无关的生活帖, 以及 OpenRouter 小幅改价 (<10%) 和非主流厂上架."""
    t = f"{r.get('title','')} {r.get('source_text','')}"
    if r.get('src') == 'doc_radar' and 'OpenRouter' in t:
        if 'openrouter.ai/~' in r.get('url', '') or not any(x in r.get('url', '') for x in ('/openai/', '/anthropic/', '/google/', '/deepseek/', '/qwen/', '/x-ai/', '/moonshotai/')):
            return 'OpenRouter 非主流'
        m = re.search(r'([\d.e-]+)/([\d.e-]+)\s*->\s*([\d.e-]+)/([\d.e-]+)', t)
        if m:
            try:
                a, b, c, d = map(float, m.groups())
                if max(abs(c - a) / a if a else 0, abs(d - b) / b if b else 0) < 0.10:
                    return 'OpenRouter 小幅改价'
            except ValueError:
                pass
    if r.get('kind') == 'news' and r.get('src') not in ('doc_radar', 'github') and r.get('sub') != '[英文长文]' and not AI_TOPIC.search(t):
        return '与 AI 无关'
    return ''


def enrich_x(row, use_llm):
    """X 帖: 拉一手 Bio + 全文 (+ 配图转录); 走 review.http_get 的 30 分钟缓存, 审稿时直接命中."""
    import review, vision_facts
    m = re.search(r'/status(?:es)?/(\d+)', row['url'])
    if not m:
        return
    raw = review.http_get(f'https://api.fxtwitter.com/status/{m.group(1)}')
    if raw:
        try:
            tw = json.loads(raw).get('tweet') or {}
            row['author_bio'] = ' '.join(((tw.get('author') or {}).get('description') or '').split())[:200]
            row['author'] = '@' + ((tw.get('author') or {}).get('screen_name') or row.get('author', '').lstrip('@'))
            if tw.get('created_timestamp'):
                row['created_at'] = float(tw['created_timestamp'])
        except ValueError:
            pass
    src = review._default_fetch(row['url'], extract_vision=use_llm) if use_llm else review._default_fetch(row['url'])
    if src:
        body, marker, images = src.partition(vision_facts.IMAGE_MARKER)
        row['source_text'] = body.strip()[:4000]
        if marker:
            row['vision'] = images.strip()[:4000]


TENSION_PROMPT = (
    '你是 @VeknQAQ 故事轨选题总编。下面每条是候选真人故事。故事必须三选一才算有张力: '
    'A=立 Flag 后光速打脸反转 (如裸辞挺老板结果老板复职); B=大额真金白银账单/删库/充完高价订阅秒封这类惨案; '
    'C=离谱奇观 (如 12 年手写证明被 Claude 截胡; AI 在急诊/助盲助聋/帮爷爷奶奶上真救了场也算)。删代码库、交工牌/裁员反杀归 A/B。普通买号被风控、配环境报错、求助帖、日常琐事一律 KILL; '
    '反例: 「V2EX 老哥海鲜市场买美区 Google 号不到一天被限制登录」= KILL。\n'
    '每条只回一行 `<编号> A|B|C|KILL`, 不要别的字。\n\n')


def llm_tension(rows):
    import llm
    if not rows:
        return {}
    body = '\n'.join(f"[{i}] {r['source_text'][:400]}" for i, r in enumerate(rows, 1))
    raw = llm.call('deepseek-v4.1-flash', [{'role': 'user', 'content': TENSION_PROMPT + body}], 'vekn-pool', fast=True) or ''  # 机械分类: 轻量思考档
    out = {}
    for m in re.finditer(r'\[?(\d+)\]?\s*[:：]?\s*(A|B|C|KILL)\b', raw):
        i = int(m.group(1))
        if 1 <= i <= len(rows):
            out[rows[i - 1]['id']] = m.group(2)
    return out


def _news_text(r):
    return f"{r.get('title','')} {r.get('source_text','')}"


def is_doc(r):
    return r.get('src') == 'doc_radar' or 'doc_radar' in (r.get('sub') or '') or bool(re.search(r'OpenRouter|Codex目录|官方故障|论坛维权', r.get('sub') or ''))


def news_rule_gate(r):
    """规则层 + 排序层 (只管 news, doc_radar 来源不拦不乘, 它已分级定分). 返回拦截原因 ('' = 放行); 放行时就地改 score."""
    if r.get('kind') != 'news' or is_doc(r):
        return ''
    txt = _news_text(r)
    hit = hardrules.news_noise(txt)
    if hit:
        return f'规则层 B2B/寒暄: {hit}'
    if 'raw_score' not in r:
        r['raw_score'] = float(r.get('score') or 0)
        r['score_mult'] = NEWS_HARD_MULT if hardrules.hard_word_hit(txt) else NEWS_SOFT_MULT
        r['score'] = round(r['raw_score'] * r['score_mult'], 1)
    return ''


def kill_log(rows_reasons):
    """被拦 news 记日志 (x_playbook/state/pool_news_kill.jsonl), 失败不阻塞."""
    if not rows_reasons:
        return
    try:
        lp = hardrules.playbook_dir() / 'state' / 'pool_news_kill.jsonl'
        lp.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(lp.with_suffix('.lock')):
            with open(lp, 'a', encoding='utf-8') as f:
                for r, why in rows_reasons:
                    f.write(json.dumps({'ts': round(time.time()), 'reason': why, 'url': r.get('url'), 'author': r.get('author'),
                                        'title': (r.get('title') or '')[:160]}, ensure_ascii=False) + '\n')
    except Exception:  # noqa: BLE001
        pass


NEWS_REVIEW_PROMPT = (
    '你是 @VeknQAQ (中文 AI 资讯号) 的新闻选题初筛员。下面每条是候选新闻。'
    'KILL 标准: ① 纯 B 端合作通稿 (某公司宣布与某大厂合作/客户案例, 没有新模型、价格、额度、开源等硬信息); '
    '② 大 V 生活/桌面/出差装备/技术选型感想等水帖; ③ 节日、会议、招聘、祝贺寒暄。'
    '其余 (新模型、价格/额度变动、封号限流、Bug 宕机、泄露、跑分、开源、大人物有料发言、行业大瓜) 一律 KEEP, 拿不准就 KEEP。\n'
    '每条只回一行 `<编号> KEEP` 或 `<编号> KILL <10 字内原因>`, 不要别的字。\n\n')


def llm_news_review(rows):
    """复核层: 一次批量调用, 返回 {id: 原因} 只含 KILL 的; 调用失败/解析不出 = 全部 KEEP."""
    import llm
    if not rows:
        return {}
    try:
        body = '\n'.join(f"[{i}] {r.get('author','')}: {_news_text(r)[:400]}" for i, r in enumerate(rows, 1))
        raw = llm.call('deepseek-v4.1-flash', [{'role': 'user', 'content': NEWS_REVIEW_PROMPT + body}], 'vekn-pool', fast=True) or ''
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for m in re.finditer(r'(?m)^\s*\[?(\d+)\]?\s*[:：.]?\s*(KEEP|KILL)\b[ \t:：]*([^\n]*)', raw):
        i = int(m.group(1))
        if m.group(2) == 'KILL' and 1 <= i <= len(rows):
            out[rows[i - 1]['id']] = (m.group(3).strip() or 'DeepSeek KILL')[:40]
    return out


def feed(path=None, budget=FEED_BUDGET_S):
    t0 = time.time()
    now = t0
    path = Path(path) if path else pool_path()
    with file_lock(path.with_suffix('.lock')):
        rows0 = prune(load_pool(path), now=now)
        atomic_write_jsonl(path, rows0)
    use_llm = sum(unused_counts(rows0).values()) < LLM_SKIP_AT
    have = {r['id'] for r in rows0}
    delivered, blocks = delivered_keys(), block_words()

    jobs = {'scan12': _bg(collect_scan12, now), 'doc_radar': _bg(collect_doc), 'meme_radar': _bg(collect_meme), 'github': _bg(collect_github), 'forums': _bg(collect_forums)}
    notes, cands = [], []
    for name, (t, box) in jobs.items():
        t.join(max(1.0, t0 + budget * 0.6 - time.time()))
        if t.is_alive():
            notes.append(f'{name} 超时未回')
            continue
        if 'e' in box:
            notes.append(f"{name} 失败: {box['e']!r}"[:120])
            continue
        for r in box.get('v') or []:
            if '_err' in r:
                notes.append(f"{name}: {r['_err']}")
            else:
                cands.append(r)

    fresh, rule_killed = [], []
    for r in cands:
        r['id'] = item_id(r['url'])
        if r['id'] in have or norm_url(r['url']) in delivered:
            continue
        hay = f"{r.get('title','')} {r.get('source_text','')}".lower()
        if any(b in hay for b in blocks):
            continue
        why = noise_gate(r) or news_rule_gate(r)  # 规则层拦 + 排序层乘
        if why:
            rule_killed.append((r, why))
            continue
        r.setdefault('author_bio', '')
        r.update({'seen_at': now, 'used': False})
        have.add(r['id'])
        fresh.append(r)

    # 富化: 每 kind 取 score 最高的若干条 X 帖拉 Bio/全文/配图转录 (并发 8, 守总时限)
    sem = threading.Semaphore(8)
    threads = []
    for k in KIND_ORDER:
        top = sorted([r for r in fresh if r['kind'] == k and re.search(r'(?:x|twitter)\.com/.+/status/', r['url'])],
                     key=lambda r: -r['score'])[:ENRICH_TOP[k]]
        for r in top:
            def _w(row=r):
                with sem:
                    enrich_x(row, use_llm)
            threads.append(_bg(_w)[0])
    tension_job = None
    stories = [r for r in fresh if r['kind'] == 'story']
    if use_llm and stories:
        tension_job = _bg(llm_tension, stories[:20])
    review_job = None
    news_rev = [r for r in fresh if r['kind'] == 'news' and not is_doc(r) and r.get('sub') != '[英文长文]']
    if use_llm and news_rev:  # 复核层: 与张力复核同受「熟料 >=6 跳过」管
        review_job = _bg(llm_news_review, sorted(news_rev, key=lambda r: (r.get('score_mult', 1), -r['score']))[:NEWS_REVIEW_MAX])  # 无硬词 (×1.0) 的先送, 最可能是水帖
    for t in threads:
        t.join(max(0.5, t0 + budget - time.time()))
    if any(t.is_alive() for t in threads):
        notes.append(f'富化超时 {sum(t.is_alive() for t in threads)} 条, 先按雷达摘要入池')
    if tension_job:
        tension_job[0].join(max(0.5, t0 + budget - time.time()))
        verdicts = tension_job[1].get('v') or {}
        if tension_job[0].is_alive():
            notes.append('DeepSeek 张力复核超时, 仅按规则门槛')
        killed = {i for i, v in verdicts.items() if v == 'KILL'}
        fresh = [r for r in fresh if r['id'] not in killed]
        if killed:
            notes.append(f'DeepSeek 张力复核 KILL {len(killed)} 条故事')
    llm_killed = []
    if review_job:
        review_job[0].join(max(0.5, t0 + budget - time.time()))
        if review_job[0].is_alive():
            notes.append('DeepSeek news 复核超时, 全部 KEEP')
        kv = {} if review_job[0].is_alive() else (review_job[1].get('v') or {})
        llm_killed = [(r, f'复核层 DeepSeek: {kv[r["id"]]}') for r in fresh if r['id'] in kv]
        fresh = [r for r in fresh if r['id'] not in kv]
    if rule_killed or llm_killed:
        notes.append(f'news 防水: 规则层拦 {len(rule_killed)} 条, DeepSeek 复核 KILL {len(llm_killed)} 条 (见 state/pool_news_kill.jsonl)')
        kill_log(rule_killed + llm_killed)

    # 富化后补到的原帖时间可能已超龄 / 正文可能命中禁词: 再过一遍
    fresh = [dict(r) for r in fresh]
    added, rows = merge(path, prune(fresh, now=now, delivered=delivered, blocks=blocks), now=now)
    return {'added': added, 'unused': unused_counts(rows), 'llm_used': use_llm,
            'seconds': round(time.time() - t0, 1), 'notes': notes}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=('feed', 'pop', 'stats'))
    ap.add_argument('--kind', choices=KIND_ORDER)
    ap.add_argument('--pool', default='', help='池文件路径 (测试用, 默认 x_playbook/state/topic_pool.jsonl)')
    ns = ap.parse_args(argv)
    path = Path(ns.pool) if ns.pool else pool_path()
    if ns.cmd == 'feed':
        res = feed(path)
        print(f"FEED_OK 新增 {res['added']} 条 | 未用 news={res['unused']['news']} story={res['unused']['story']} meme={res['unused']['meme']}"
              f" | 大模型步骤={'开' if res['llm_used'] else '跳过(熟料>=6)'} | {res['seconds']}s")
        for n in res['notes']:
            print('  NOTE', n)
        return 0
    if ns.cmd == 'pop':
        r = pop(path, ns.kind)
        if r is None:
            print('POOL_EMPTY')
            return 0
        print(json.dumps(r, ensure_ascii=False))
        return 0
    with file_lock(path.with_suffix('.lock')):
        rows = prune(load_pool(path))
        atomic_write_jsonl(path, rows)
    print(json.dumps(unused_counts(rows), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
