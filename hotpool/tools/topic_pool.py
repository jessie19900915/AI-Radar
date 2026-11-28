#!/usr/bin/env python3
"""X 号 @VeknQAQ 后台热点候选池 (用户 2026-11-15 22:10 同意搭; 22:11 补「国内国外不同步」信息差加分)
源: ① fxtwitter 盯大厂/大佬本人号 (原创, 近 24h 拉, 近 6h 为主, 信息差题英文 24h 内都算新)
    ② 可用 RSS (见 x_playbook/feed_sources_1115.md), 近 12h
    ③ 中文老师号 (groupchat.py CN + collect_bigv.py ACC) 近 24h: 每条 +8 热度分 (上限 25, 用户 11-15 22:29 热点也可选); 信息差 +10
聚类: deepseek-v4.1-flash (OpenCode Go, 调用同 groupchat.py) 一次; 失败退回关键词实体粗聚类
打分 (0-100): 英文独立来源数×10 (≤30) + 大厂/大佬本人发 25 + 互动 ≤20 + 中文区在聊 15 (可选)
    + 信息差 20 (英文已火、中文 0 条, arbitrage=true) + 时效 ≤20 (普通题 12h 衰减; 信息差题 24h 衰减)
输出: /workspace/x_playbook/topic_pool.json + topic_pool.md (前 10)
用法: python3 topic_pool.py [--no-llm]   只读, 不登录 X, 不发帖。"""
import json, os, re, sys, time, hashlib, math, subprocess, html, urllib.request, concurrent.futures as cf
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import datetime as dt

T0 = time.time(); NOW = time.time()
OUT_J = '/workspace/x_playbook/topic_pool.json'; OUT_M = '/workspace/x_playbook/topic_pool.md'
CACHE = '/workspace/work/topic_pool_cache'; os.makedirs(CACHE, exist_ok=True)
TTL = 8 * 60  # 缓存 8 分钟, 定时 10 分钟跑一次时下一轮会重拉
UA = 'Mozilla/5.0'
FAIL = []

# 大厂/大佬本人号 (不存在的号 fxtwitter 404 自动跳过)
EN_ORG = "OpenAI OpenAIDevs ChatGPTapp AnthropicAI claudeai GoogleDeepMind GoogleAI GeminiApp xai deepseek_ai Alibaba_Qwen Kimi_Moonshot MistralAI nvidia AIatMeta MetaAI perplexity_ai cursor_ai".split()
EN_BIG = "sama elonmusk DarioAmodei demishassabis OfficialLoganK gdb satyanadella sundarpichai JensenHuang karpathy bcherny thsottiaux alexandr_wang".split()
# 外网爆料/大 V (bigv_alert.py 名单): 不算「本人发」, 只算英文独立来源 + 互动, 用于判断英文区已火
EN_HOT = [a for a in """OpenAIDevs thsottiaux polynoamial markchen90 kevinweil nickaturley alexalbert__ mikeyk jackclarkSF JeffDean
antigravity joshwoodward grok MoonshotAI ylecun AndrewYNg emollick swyx simonw levelsio rauchg nearcyan tszzl deedydas
testingcatalog btibor91 legit_api apples_jimmy chatgpt21 kimmonismus scaling01 AndrewCurran ns123abc slow_developer
rowancheung TheRundownAI dwarkesh_sp mattshumer_ bindureddy Yuchenj_UW arankomatsuzaki _akhaliq teortaxesTex
iruletheworldmo vitrupo Hesamation AravSrinivas""".split() if a not in EN_ORG + EN_BIG]
EN_ACC = EN_ORG + EN_BIG  # 「本人发」+25 只认这两组
CN_ACC = sorted(set(""" leo114119 YxzRainy xueyu1125 xiangning0 xKaka1456 ohayou792 laopai1990 Stargridcompass j4kcdq
ohayou792 dotey leo114119 Lihuayu06 HiTw93 fankaishuoai EianLu UFO2002616 heydengai YxzRainy GKev1n
xKaka1456 piazzzzzz laopai1990 xluchuan xueyu1125 xiangning0 mtrainier2020 Dicklong1999
pu3he jimmyhuli wangzhian8848 _FORAB MinLiBuilds Asehunyoyo shx7016 ahuangchat""".split()))
RSS = {
    'openai_blog': 'https://openai.com/blog/rss.xml',
    'deepmind_blog': 'https://deepmind.google/blog/rss.xml',
    'google_ai_blog': 'https://blog.google/technology/ai/rss/',
    'mistral_news': 'https://mistral.ai/news/rss',
    'hf_blog': 'https://huggingface.co/blog/feed.xml',
    'hackernews': 'https://news.ycombinator.com/rss',
    'qbitai': 'https://www.qbitai.com/feed',
}
OFFICIAL_FEEDS = {'openai_blog', 'deepmind_blog', 'google_ai_blog', 'mistral_news'}
AI_KW = re.compile(r"(?i)\b(ai|agi|gpt|openai|chatgpt|codex|claude|anthropic|gemini|deepmind|grok|xai|llm|llms|model|models|nvidia|gpu|deepseek|qwen|kimi|mistral|llama|agent|agents|transformer|inference|sora|veo|copilot|cursor|altman|hugging ?face)\b")

# ---------- 抓取: 缓存 + 429 指数退避 ----------
def fetch(url, kind='json', ttl=TTL, tries=4):
    key = os.path.join(CACHE, hashlib.md5(url.encode()).hexdigest())
    if os.path.exists(key) and NOW - os.path.getmtime(key) < ttl:
        raw = open(key, 'rb').read()
        return json.loads(raw) if kind == 'json' else raw
    delay = 2
    for i in range(tries):
        if time.time() - T0 > 40: break  # 给聚类留时间
        try:
            if kind == 'json':
                r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=15)
                raw = r.read()
            else:  # RSS 走 curl -L (openai / blog.google 需要跟跳转)
                p = subprocess.run(['curl', '-sL', '--compressed', '-m', '15', '-A', UA, '-w', '\n%{http_code}', url], capture_output=True)
                raw, code = p.stdout.rsplit(b'\n', 1)
                code = int(code or 0)
                if code == 429: raise urllib.error.HTTPError(url, 429, '429', None, None)
                if code >= 400 or code == 0: raise RuntimeError(f'HTTP {code}')
            open(key, 'wb').write(raw)
            return json.loads(raw) if kind == 'json' else raw
        except urllib.error.HTTPError as e:
            if e.code == 404:  # fxtwitter 偶发假 404 (实测同号换参数就 200), 换参数重试一次
                if 'count=30' in url: time.sleep(1); return fetch(url.replace('count=30', 'count=20'), kind, ttl, 2)
                if 'count=20' in url: time.sleep(2); return fetch(url.replace('?count=20', ''), kind, ttl, 2)
                open(key, 'w').write('{"_404": true}')  # 负缓存 8 分钟, 免得每轮都重试
                return {'_404': True}
            if e.code == 429 or e.code >= 500:
                time.sleep(delay); delay *= 2; continue
            break
        except Exception:
            time.sleep(1)
    # 失败退回过期缓存
    if os.path.exists(key):
        raw = open(key, 'rb').read()
        try: return json.loads(raw) if kind == 'json' else raw
        except Exception: pass
    return None

def tw_time(s):
    return s.get('created_timestamp') or dt.datetime.strptime(s['created_at'], "%a %b %d %H:%M:%S %z %Y").timestamp()

def profile(acc, region, max_h):
    d = fetch(f"https://api.fxtwitter.com/2/profile/{acc}/statuses?count=30")
    if d is None: FAIL.append(f'x:@{acc}(网络/429)'); return []
    if d.get('_404') or d.get('code') == 404: FAIL.append(f'x:@{acc}(404 不存在/不可读)'); return []
    out = []
    for s in d.get('results', []):
        try: ts = tw_time(s)
        except Exception: continue
        if NOW - ts > max_h * 3600: continue
        if (s.get('author') or {}).get('screen_name', '').lower() != acc.lower(): continue  # 去转推
        if s.get('replying_to') and region == 'cn': continue
        if s.get('replying_to') and region == 'en' and (s.get('replying_to') or {}).get('screen_name', '').lower() != acc.lower():
            continue  # 英文只要原创 (自串 thread 保留)
        txt = (s.get('text') or '').strip()
        q = s.get('quote') or {}
        if acc not in EN_ORG and not AI_KW.search(txt + ' ' + (q.get('text') or '')): continue  # 大佬个人号只要 AI 相关 (老马发火箭不算)
        if q.get('text'): txt += f"\n[引用 @{(q.get('author') or {}).get('screen_name','')}] {q['text'][:200]}"
        out.append({'src': f'@{acc}', 'region': region, 'kind': 'x', 'url': s.get('url') or f"https://x.com/{acc}/status/{s['id']}",
                    'ts': ts, 'text': txt[:500], 'views': s.get('views') or 0, 'likes': s.get('likes') or 0,
                    'reposts': s.get('reposts') or 0, 'official': acc in EN_ACC})
    return out

def rss(name, url, max_h=12):
    raw = fetch(url, kind='xml')
    if raw is None: FAIL.append(f'rss:{name}'); return []
    if raw[:2] == b'\x1f\x8b':  # deepmind 不带头直接回 gzip
        import gzip; raw = gzip.decompress(raw)
    try: root = ET.fromstring(raw)
    except Exception: FAIL.append(f'rss:{name}(解析失败)'); return []
    out = []
    items = root.iter('item')
    atom = '{http://www.w3.org/2005/Atom}'
    lst = list(items) or list(root.iter(atom + 'entry'))
    for it in lst:
        g = lambda t: (it.findtext(t) or it.findtext(atom + t) or '').strip()
        title = html.unescape(g('title'))
        link = g('link') or ((it.find(atom + 'link').get('href')) if it.find(atom + 'link') is not None else '')
        ds = g('pubDate') or g('published') or g('updated') or g('{http://purl.org/dc/elements/1.1/}date')
        try:
            ts = parsedate_to_datetime(ds).timestamp()
        except Exception:
            try: ts = dt.datetime.fromisoformat(ds.replace('Z', '+00:00')).timestamp()
            except Exception: continue
        if NOW - ts > max_h * 3600: continue
        if name == 'hackernews' and not AI_KW.search(title): continue
        desc = re.sub(r'<[^>]+>', ' ', html.unescape(g('description') or g('summary')))[:200]
        out.append({'src': name, 'region': 'cn' if name == 'qbitai' else 'en', 'kind': 'rss', 'url': link, 'ts': ts,
                    'text': (title + ' — ' + desc).strip(' —'), 'views': 0, 'likes': 0, 'reposts': 0,
                    'official': name in OFFICIAL_FEEDS, 'feed_cn': name == 'qbitai'})
    if name == 'hackernews' and lst and not out: pass
    return out

# ---------- 并发抓 ----------
items = []
with cf.ThreadPoolExecutor(12) as ex:
    futs = [ex.submit(profile, a, 'en', 24) for a in EN_ACC + EN_HOT]
    futs += [ex.submit(profile, a, 'cn', 24) for a in CN_ACC]
    futs += [ex.submit(rss, n, u) for n, u in RSS.items()]
    for f in futs:
        try: items += f.result()
        except Exception as e: FAIL.append(f'err:{e}')
T_FETCH = time.time() - T0
# 英文号近 6h 为主; 6-24h 的只在信息差判断里有用 (先留着, 聚类后再按规则算分)
for i, it in enumerate(items): it['i'] = i
en = [x for x in items if x['region'] == 'en']; cn = [x for x in items if x['region'] == 'cn']

# ---------- 聚类 ----------
def call(model, msgs, sess, tmo=60):  # 同 groupchat.py
    url = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
    body = {"model": model, "messages": msgs, "max_tokens": 6000, "thinking": {"type": "disabled"}}  # 关思考: 实测 13s vs >60s
    p = subprocess.run(['curl', '-s', '-m', str(tmo), url, '-H', 'Content-Type: application/json', '-H', f'x-opencode-session: {sess}',
                        '-A', 'hark-agent/1.0', '-d', '@-'], input=json.dumps(body), capture_output=True, text=True)
    try: return json.loads(p.stdout)['choices'][0]['message']['content'].strip()
    except Exception: return ''

ENT = ["GPT-?\\d[\\w.]*", "Codex", "Claude", "Opus", "Sonnet", "Haiku", "Gemini", "Veo", "Sora", "Grok", "DeepSeek", "Qwen", "Kimi", "Mistral",
       "Llama", "Nano Banana", "Astra", "Fable", "Hydrogen", "Carbon", "Mythos", "Antigravity", "Cursor", "NVIDIA|英伟达|老黄|黄仁勋",
       "Altman|奥特曼|sama", "Musk|马斯克|老马", "Dario|达里奥", "xAI", "Anthropic|A/", "OpenAI|OA", "DeepMind|谷歌|Google"]
def kw_cluster(pool):
    groups = {}
    for x in pool:
        hit = next((e for e in ENT if re.search(e, x['text'], re.I)), None)
        groups.setdefault(hit or f"_solo{x['i']}", []).append(x['i'])
    return [{'title': (k.split('|')[0].replace('\\d[\\w.]*', '').replace('-?', '-') if not k.startswith('_solo') else items[v[0]]['text'][:40]),
             'ids': v} for k, v in groups.items()]

clusters = None; method = 'keyword'
CN_AI = re.compile(r"(?i)AI|GPT|OA|A/|Claude|Gemini|Grok|DeepSeek|Qwen|Kimi|模型|大模型|智能|算力|英伟达|老黄|奥特曼|老马|达里奥|Codex|Cursor|额度|订阅|封号|Agent|智能体|豆包|千问|谷歌")
cn_llm = sorted([x for x in items if x['region'] == 'cn' and CN_AI.search(x['text'])], key=lambda x: -x['views'])[:120]
cn_drop = [x for x in items if x['region'] == 'cn' and x not in cn_llm]
if '--no-llm' not in sys.argv and items:
    pool = [x for x in items if x['region'] == 'en'] + cn_llm
    lines = '\n'.join(f"{x['i']}|{x['region']}|{x['src']}|{x['text'][:110].replace(chr(10), ' ')}" for x in pool)
    prompt = ("下面是 AI 圈近 24 小时的帖子/新闻, 每行 编号|区域|来源|内容。按「同一件具体事情」聚类 (同一模型发布、同一人物动态、同一事件算一类; "
              "泛泛聊 AI 的单独成类)。与 AI 无关 (火箭、政治、体育) 或纯个人行程/自我宣传/招聘的, title 写「非AI」。中文帖要和英文帖对上同一件事。\n只输出 JSON 数组, 不要解释: "
              '[{"title":"中文短标题(≤20字, 点名主角)","ids":[编号...]}]\n每个编号最多出现一次。\n\n' + lines)
    for _ in range(2):
        left = int(85 - (time.time() - T0))
        if left < 15: break
        r = call('deepseek-v4.1-flash', [{"role": "user", "content": prompt}], 'vekn-topicpool', left)
        m = re.search(r'\[.*\]', r, re.S)
        try:
            clusters = json.loads(m.group(0)); method = 'deepseek-v4.1-flash'; break
        except Exception: clusters = None
if not clusters: clusters = kw_cluster(items)

# ---------- 打分 ----------
def age_h(ts): return max(0.0, (NOW - ts) / 3600)
def bj(ts): return dt.datetime.fromtimestamp(ts, dt.timezone(dt.timedelta(hours=8))).strftime('%m-%d %H:%M')
used = set(); topics = []
for c in clusters:
    ids = [i for i in c.get('ids', []) if isinstance(i, int) and 0 <= i < len(items) and i not in used]
    used.update(ids)
    if not ids or re.search(r'非AI|Starship|星舰|火箭', c.get('title') or ''): continue  # LLM 偶尔漏标, 火箭类硬剔
    xs = [items[i] for i in ids]
    E = [x for x in xs if x['region'] == 'en']; C = [x for x in xs if x['region'] == 'cn']
    cn_x = [x for x in C if x['kind'] == 'x']
    cn_n = len(cn_x)
    if not E and not C: continue
    e_recent = [x for x in E if age_h(x['ts']) <= 6 or x['kind'] == 'rss']
    srcs = {x['src'] for x in E}
    official = any(x['official'] for x in E)
    eng = max([x['views'] + 30 * x['likes'] + 50 * x['reposts'] for x in E] or [0])
    eng_pts = min(20, round(20 * math.log10(1 + eng) / 7)) if eng else (5 if any(x['src'] == 'hackernews' for x in E) else 0)
    # 英文区「已火」: 本人发且有互动 / 互动很高 (加权≈27 万+) / ≥2 个独立英文源; 单个大 V 普通帖不算
    en_hot = bool(E) and ((official and eng_pts >= 10) or eng_pts >= 15 or len(srcs) >= 2)
    arbitrage = en_hot and cn_n == 0
    first_en = min([x['ts'] for x in E] or [NOW]); first_cn = min([x['ts'] for x in C] or [NOW])
    first_seen = min(first_en, first_cn)
    # 时效: 信息差题以「中文区首次出现」为准 (中文还没出现 = 对中文区还是新的), 英文 24h 内都算新
    if arbitrage:
        fresh = round(20 * max(0, 1 - age_h(first_en) / 24))
    else:
        newest = max(x['ts'] for x in xs)
        fresh = round(20 * max(0, 1 - age_h(newest) / 12))
    score = min(30, 10 * len(srcs)) + (25 if official else 0) + eng_pts + (min(25, 8 * cn_n) if cn_n else 0) + (10 if arbitrage else 0) + fresh
    skip = ''
    if E and not e_recent and not arbitrage and not C: skip = '英文源都超过 6 小时且不够火'
    elif not E and not cn_x: skip = '只有中文媒体 RSS, 无英文源/老师号'
    top = max(xs, key=lambda x: (x['views'] + 30 * x['likes'], x['official'], x['ts']))
    topics.append({'title': c.get('title') or top['text'][:30], 'score': min(100, score), 'arbitrage': arbitrage,
                   'skip_reason': skip, 'first_seen': bj(first_seen) + ' CST', 'first_seen_cn': (bj(first_cn) + ' CST') if C else None,
                   'cn_teacher_posts_24h': cn_n, 'en_sources': sorted(srcs), 'official_or_bigshot': official,
                   'max_engagement': eng, 'sources': [x['url'] for x in sorted(xs, key=lambda x: -x['views'])][:8],
                   'top_post_text': top['text'][:400], 'top_post_src': top['src'],
                   'breakdown': {'sources': min(30, 10 * len(srcs)), 'official': 25 if official else 0, 'engagement': eng_pts,
                                 'cn_hot': min(25, 8 * cn_n) if cn_n else 0, 'arbitrage': 10 if arbitrage else 0, 'fresh': fresh}})
# 纯中文老师闲聊 (无英文源) 往后排: 只有中文 X 帖且没英文源的题仍保留 (中文区在聊), 但分低
topics.sort(key=lambda t: (t['skip_reason'] == '', t['score']), reverse=True)
meta = {'generated_at': bj(NOW) + ' CST', 'elapsed_s': round(time.time() - T0, 1), 'fetch_s': round(T_FETCH, 1),
        'cluster_method': method, 'items': {'en': len(en), 'cn': len(cn)}, 'failed_sources': FAIL}
json.dump({'meta': meta, 'topics': topics}, open(OUT_J, 'w'), ensure_ascii=False, indent=1)

md = [f"# 热点候选池 {meta['generated_at']} (耗时 {meta['elapsed_s']}s, 聚类 {method}, 英文 {len(en)} 条 / 中文 {len(cn)} 条)", '']
for k, t in enumerate([t for t in topics if not t['skip_reason']][:10], 1):
    md.append(f"{k}. **{t['title']}** — {t['score']} 分{' 🔀信息差' if t['arbitrage'] else ''} | 首见 {t['first_seen']} | 中文老师 {t['cn_teacher_posts_24h']} 条 | 英文源 {', '.join(t['en_sources']) or '-'}")
    md.append(f"   {t['top_post_src']}: {t['top_post_text'][:140].replace(chr(10), ' ')}")
    md.append(f"   {' '.join(t['sources'][:3])}")
sk = [t for t in topics if not t['skip_reason'] and t['cn_teacher_posts_24h'] >= 3]
if sk: md += ['', '## 中文区正热 (可选, 须换角度)'] + [f"- {t['title']} ({t['cn_teacher_posts_24h']} 条)" for t in sk[:10]]
if FAIL: md += ['', '## 失败源', ', '.join(FAIL)]
open(OUT_M, 'w').write('\n'.join(md) + '\n')
print(json.dumps(meta, ensure_ascii=False))
for t in [t for t in topics if not t['skip_reason']][:5]:
    print(t['score'], 'ARB' if t['arbitrage'] else '', t['title'], t['breakdown'])
