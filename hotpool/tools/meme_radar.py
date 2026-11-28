#!/usr/bin/env python3
"""破圈四合一内容雷达 v3.2 (搞笑AI视频 · 搞笑AI图片 · 搞笑段子 · AI高感染力真人故事):
用法:
  python3 tools/meme_radar.py [--kind all|video|image|joke|story] [条数=8] [--mark]   # 默认只看不记 seen
  python3 tools/meme_radar.py --mark-uid <uid> [...]                              # 交稿后只记交掉的那条
四条独立抓取轨道:
  1. video (搞笑AI视频): 扫外网 AI 视频整活号与 Reddit r/aivideo, r/SoraAi, r/ChatGPT 视频帖 -> 交稿走「引用原视频帖 + 1句≤35字神补刀」;
  2. image (搞笑AI图片/神截图): 扫 Reddit r/ProgrammerHumor, r/ClaudeAI, r/ChatGPT, r/weirddalle 梗图与 X 高赞比配图帖;
  3. joke  (纯文搞笑段子): 扫 X 极客短文本高赞阅比(likes/views >= 2.2%)冷幽默神吐槽;
  4. story (AI感染力真人故事): 扫 Reddit r/ChatGPT, r/ClaudeAI, r/singularity 高赞真人亲历长帖(救命/助老/逆袭/长情羁绊) -> 交稿走 `--mode story` 白描克制叙述!
"""
import argparse, concurrent.futures as cf, datetime as dt, json, re, subprocess, sys, urllib.request, xml.etree.ElementTree as ET
from types import SimpleNamespace
from pathlib import Path
import threading, time
_REDDIT_SEM = threading.Semaphore(2)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import file_lock

REDDIT_UA = 'linux:vekn.x.radar:v3.2 (by /u/veknqaq)'
REDDIT_MEME_SUBS = ('ProgrammerHumor', 'ClaudeAI', 'ChatGPT', 'Cursor', 'weirddalle')
REDDIT_VIDEO_SUBS = ('aivideo', 'SoraAi', 'ChatGPT', 'ClaudeAI')
REDDIT_STORY_SUBS = ('ChatGPT', 'ClaudeAI', 'singularity', 'OpenAI', 'LocalLLaMA', 'cscareerquestions', 'ExperiencedDevs')
# 职场版块噪声大, 只收带 AI/大厂词的帖
REDDIT_NEED_AI = ('cscareerquestions', 'ExperiencedDevs')
# X 行业内幕/吃瓜号 (只进 story 轨道)
X_DRAMA = ('deedydas', 'GergelyOrosz', 'TrungTPhan', 'litcapital')
# V2EX 只收 AI 强相关 (TECH_KW 里的 AI 词) + 回复 >=30 (用户 2026-11-25 14:23)
V2EX_AI_KW = re.compile(r'(?i)\b(ai|llm|gpt|chatgpt|claude|gemini|cursor|copilot|codex|openai|anthropic|deepseek|xai)\b|大模型|模型')
V2EX_MIN_REPLIES = 30
TECH_KW = re.compile(r'(?i)\b(ai|llm|gpt|claude|gemini|cursor|copilot|openai|anthropic|nvidia|google|meta|microsoft|apple|amazon|tesla|xai|deepseek|spacex)\b|大厂|程序员|模型|字节|腾讯|阿里|华为|裁员|离职|跳槽|面试|账单|封号|前端|后端|码农|老板|工位|offer')

X_HUMOR_AND_VIDEO = (
    'AISafetyMemes', 'slow_developer', 'minchoi', 'ProperPrompter', 'CuriousRefuge',
    'bilawalsidhu', 'levelsio', 'theo', 'nearcyan', 'tszzl', 'karpathy', 'swyx',
    'emollick', 'rowancheung', 'TheRundownAI', 'LinusEkenstam', 'NickADobos'
)

AI_KW = re.compile(
    r'(?i)\b(ai|llm|gpt|claude|gemini|cursor|copilot|sora|veo|kling|runway|midjourney|vibe\s*cod|prompt|token|hallucinat|agent|deepseek|openai|anthropic)\b'
)
STORY_KW = re.compile(
    r'(?i)\b(saved\s+my|hospital|doctor|diagnos|cancer|emergency|father|mother|dad|mom|grandpa|grandma|autis|blind|deaf|passed\s+away|years\s+old|small\s+business|changed\s+my\s+life|helped\s+me|cried|tears'
    r'|quit|quits|resign(?:ed)?|fired|laid\s+off|layoffs?|coworker|my\s+boss|ceo|nvidia|openai|cursor|bill|charged|deleted\s+prod\w*|aged\s+poorly|regret)\b'
)


def _get_json(url):
    headers = {'User-Agent': REDDIT_UA if 'reddit.com' in url else 'hark-agent/3.2'}
    try:
        req = urllib.request.Request(url, headers=headers)
        return json.load(urllib.request.urlopen(req, timeout=20))
    except Exception:
        if 'www.reddit.com' in url and '.json' in url:
            # 云机房 IP 若被 www.reddit.com 拦 JSON, 自动回退 old.reddit.com 与 Atom RSS
            try:
                req2 = urllib.request.Request(url.replace('www.reddit.com', 'old.reddit.com'), headers=headers)
                return json.load(urllib.request.urlopen(req2, timeout=20))
            except Exception:
                rss_u = url.replace('.json', '.rss')
                xml_raw = urllib.request.urlopen(urllib.request.Request(rss_u, headers=headers), timeout=20).read().decode('utf-8', errors='replace')
                root = ET.fromstring(xml_raw)
                ns = {'a': 'http://www.w3.org/2005/Atom'}
                children = []
                for entry in root.findall('a:entry', ns):
                    eid = (entry.findtext('a:id', '', ns) or '')[-6:]
                    title = entry.findtext('a:title', '', ns) or ''
                    content = re.sub(r'<[^>]+>', ' ', entry.findtext('a:content', '', ns) or '')
                    link_el = entry.find('a:link', ns)
                    href = link_el.attrib.get('href', '') if link_el is not None else ''
                    m_img = re.search(r'https://i\.redd\.it/[^\s"\'<>]+', entry.findtext('a:content', '', ns) or '')
                    children.append({'data': {
                        'id': eid, 'title': title, 'selftext': content.strip(), 'score': 400, 'upvote_ratio': 0.9,
                        'link_flair_text': 'meme', 'permalink': re.sub(r'^https?://[^/]+', '', href),
                        'url_overridden_by_dest': m_img.group(0) if m_img else href,
                    }})
                return {'data': {'children': children}}
        raise


GET_JSON_FN = _get_json
PREFETCH_WORKERS = 8
# 2026-11-25 14:50 扩: 职场反转 / 天价账单 / 删库 / 交工牌裁员反杀 / 温情急诊, 中英双语.
# DeepSeek 搜索接口 query 超 ~128 字符报 400, 故拆成多条短查询并发跑, 结果只留 3 天内的一手帖.
DS_STORY_QUERIES = [
    {"query": "site:reddit.com AI OR Claude OR Cursor quit OR fired OR rehired OR laid off OR turned in badge OR CEO back", "count": 8, "need_content": True},
    {"query": "site:reddit.com Claude OR Cursor OR GPT API bill OR charged OR deleted production OR deleted codebase OR wiped OR rm -rf", "count": 8, "need_content": True},
    {"query": "site:reddit.com ChatGPT OR Claude saved my life OR hospital OR ER OR blind OR deaf OR grandpa", "count": 8, "need_content": True},
    {"query": "site:v2ex.com AI 裸辞 OR 复职 OR 打脸 OR 交工牌 OR 裁员 反杀 OR 天价账单 OR 删库 OR 删了代码库", "count": 8, "need_content": True},
]
DS_STORY_QUERY = DS_STORY_QUERIES[0]  # 兼容旧引用
DS_STORY_MAX_AGE_D = 3



def v2ex_ok(t):
    """V2EX 候选门槛: AI 强相关 + 回复数 >= 30 (pool_feed 共用)."""
    title = (t.get('title') or '').strip()
    body = (t.get('content') or '').strip()
    return int(t.get('replies') or 0) >= V2EX_MIN_REPLIES and bool(V2EX_AI_KW.search(title + ' ' + body[:600]))


def _ds_one(q):
    return subprocess.run(['curl', '-fsSL', '-m', '20', 'https://api.deepseek.com/v1/tools/search',
                           '-H', 'Content-Type: application/json', '-d', json.dumps(q)],
                          capture_output=True, text=True, encoding='utf-8', errors='replace')


def _ds_story_search():
    """多条短查询并发, 合并成一个 {'results': [...]} 的伪进程结果 (returncode 0 = 至少一条成功)."""
    merged, ok = [], False
    with cf.ThreadPoolExecutor(len(DS_STORY_QUERIES)) as ex:
        for p in ex.map(_ds_one, DS_STORY_QUERIES):
            try:
                if p.returncode == 0 and p.stdout.strip():
                    merged += json.loads(p.stdout).get('results', [])
                    ok = True
            except Exception:
                pass
    return SimpleNamespace(returncode=0 if ok else 1, stdout=json.dumps({'results': merged}, ensure_ascii=False))


DS_FIRSTHAND = re.compile(r'(?i)^https?://(?:[\w-]+\.)?(?:reddit\.com/r/\w+/comments/|v2ex\.com/t/\d+|news\.ycombinator\.com/item\?id=\d+|(?:x|twitter)\.com/\w+/status/\d+)')


def _ds_recent(pub, now_d=None, max_days=DS_STORY_MAX_AGE_D):
    """DeepSeek 结果日期 (如 'Wed 2026-11-04 12:00 AM CST' / '2026-11-04'), 无日期或超 max_days 天返回 False."""
    m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', pub or '')
    if not m:
        return False
    try:
        d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    today = (now_d or dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))).date()
    return 0 <= (today - d).days <= max_days


def _ds_clean_url(u):
    u = (u or '').split('#')[0]
    if 'v2ex.com/t/' in u:
        m = re.search(r'v2ex\.com/t/(\d+)', u)
        return f'https://www.v2ex.com/t/{m.group(1)}' if m else u
    if 'reddit.com/' in u or '/status/' in u:
        return u.split('?')[0]
    return u


def _plan_urls(kind):
    """按 kind 列出本轮要抓的全部 URL (与下方各轨道循环用到的 URL 一一对应)."""
    urls = []
    if kind in ('all', 'video', 'image', 'joke'):
        subs = set(REDDIT_MEME_SUBS) | (set(REDDIT_VIDEO_SUBS) if kind in ('all', 'video') else set())
        urls += [f'https://www.reddit.com/r/{sub}/top.json?t=day&limit=12' for sub in sorted(subs)]
    if kind in ('all', 'story'):
        urls += [f'https://www.reddit.com/r/{sub}/top.json?t=week&limit=15' for sub in REDDIT_STORY_SUBS]
        urls.append('https://hn.algolia.com/api/v1/search?tags=story&numericFilters=points>180&hitsPerPage=15&query=AI+OR+Claude+OR+GPT')
        urls.append('https://www.v2ex.com/api/topics/hot.json')
        urls += [f'https://api.fxtwitter.com/2/profile/{h}/statuses?count=15' for h in X_DRAMA]
    if kind in ('all', 'video', 'image', 'joke', 'story'):
        urls += [f'https://api.fxtwitter.com/2/profile/{h}/statuses?count=15' for h in X_HUMOR_AND_VIDEO]
    return list(dict.fromkeys(urls))


def _prefetch(kind):
    """ThreadPoolExecutor(8) 并发预取 (2026-11-25 14:18 提速), 结果按原顺序交给各轨道循环, 输出与去重不变."""
    urls = _plan_urls(kind)
    fetch = GET_JSON_FN
    results = {}

    def _one(u):
        try:
            if 'reddit.com' in u:
                with _REDDIT_SEM:  # 防 Reddit 瞬时并发 429 (用户 2026-11-25 15:46)
                    time.sleep(0.4)
                    return u, True, fetch(u)
            return u, True, fetch(u)
        except Exception as e:
            return u, False, e

    ds_proc = None
    with cf.ThreadPoolExecutor(PREFETCH_WORKERS) as ex:
        ds_fut = ex.submit(_ds_story_search) if kind in ('all', 'story') else None
        for u, ok, val in ex.map(_one, urls):
            results[u] = (ok, val)
        if ds_fut is not None:
            try:
                ds_proc = ds_fut.result()
            except Exception:
                ds_proc = None

    def get(u):
        if u in results:
            ok, val = results[u]
            if ok:
                return val
            raise val
        return fetch(u)
    return get, ds_proc


def collect_viral(seen_ids, kind='all'):
    _get, ds_proc = _prefetch(kind)
    items = []  # (score, category, uid, source_label, text_snippet, post_url, media_url, writing_tip)

    # 1. Reddit 视频 / 图片 / 段子
    if kind in ('all', 'video', 'image', 'joke'):
        subs = set(REDDIT_MEME_SUBS) | (set(REDDIT_VIDEO_SUBS) if kind in ('all', 'video') else set())
        for sub in sorted(subs):
            try:
                d = _get(f'https://www.reddit.com/r/{sub}/top.json?t=day&limit=12')
                for ch in (d.get('data') or {}).get('children', []):
                    p = ch.get('data') or {}
                    rid = p.get('id', '')
                    uid = f'rd_{rid}'
                    if not rid or uid in seen_ids or p.get('over_18'):
                        continue
                    title = (p.get('title') or '').strip()
                    selftext = (p.get('selftext') or '').strip()
                    flair = (p.get('link_flair_text') or '').lower()
                    score = int(p.get('score') or 0)
                    if score < 200:
                        continue
                    if sub == 'ProgrammerHumor' and not AI_KW.search(title + ' ' + selftext):
                        continue

                    media_url = p.get('url_overridden_by_dest') or ''
                    is_vid = bool(p.get('is_video')) or 'v.redd.it' in media_url or sub in ('aivideo', 'SoraAi')
                    is_img = not is_vid and bool(re.search(r'\.(?:jpg|jpeg|png|gif|webp)$|i\.redd\.it|reddit\.com/gallery', media_url, re.I))
                    link = f"https://www.reddit.com{p.get('permalink','')}"

                    if is_vid and kind in ('all', 'video'):
                        items.append((
                            score, 'video', uid, f'r/{sub}', title, link, media_url or link,
                            '搞笑AI视频: 建议只写 1 句(≤35字)神补刀, 绝不文字复述视频动作 (--mode meme)'
                        ))
                    elif is_img and kind in ('all', 'image'):
                        items.append((
                            score, 'image', uid, f'r/{sub}', title, link, media_url,
                            '搞笑AI图片/神截图: 先看清图中梗点, 配 1-2 句国内订阅/打工嘴替吐槽 (--mode meme)'
                        ))
                    elif not is_vid and not is_img and len(selftext) <= 240 and (
                        any(k in flair for k in ('meme', 'funny', 'humor', 'joke')) or sub == 'ProgrammerHumor'
                    ) and kind in ('all', 'joke'):
                        snippet = f"{title} {selftext}".strip()[:200]
                        items.append((
                            score, 'joke', uid, f'r/{sub}', snippet, link, '',
                            '搞笑段子: 本土化到程序员/订阅党日常痛点, 讲完笑点即停 (--mode meme)'
                        ))
            except Exception:
                pass

    # 2. Reddit 高感染力 AI 真人故事
    if kind in ('all', 'story'):
        for sub in REDDIT_STORY_SUBS:
            try:
                d = _get(f'https://www.reddit.com/r/{sub}/top.json?t=week&limit=15')
                for ch in (d.get('data') or {}).get('children', []):
                    p = ch.get('data') or {}
                    rid = p.get('id', '')
                    uid = f'rd_story_{rid}'
                    if not rid or uid in seen_ids or p.get('over_18'):
                        continue
                    title = (p.get('title') or '').strip()
                    selftext = (p.get('selftext') or '').strip()
                    score = int(p.get('score') or 0)
                    ratio = float(p.get('upvote_ratio') or 0)
                    if sub in REDDIT_NEED_AI and not TECH_KW.search(title + ' ' + selftext):
                        continue
                    if score >= 350 and ratio >= 0.85 and 180 <= len(selftext) <= 6000 and STORY_KW.search(title + ' ' + selftext):
                        link = f"https://www.reddit.com{p.get('permalink','')}"
                        flat = re.sub(r'\s+', ' ', selftext)[:240]  # 提出 f-string: <=3.11 不许 {} 内有反斜杠
                        excerpt = f"{title} || 摘录: {flat}"
                        items.append((
                            score, 'story', uid, f'r/{sub}', excerpt, link, '',
                            'AI感染力故事: 必带 `--mode story`, 写「有个外网老哥…」或直接写人干了啥 (禁「Reddit 一位网友」论坛搬运腔), 白描最戳心的1个真实细节, 严禁「科技向善/有了温度」煽情腔!'
                        ))
            except Exception:
                pass

        # 补充 Hacker News 官方开放接口的高赞 AI 真人经历/复盘帖 (免鉴权零 429)
        try:
            hn = _get('https://hn.algolia.com/api/v1/search?tags=story&numericFilters=points>180&hitsPerPage=15&query=AI+OR+Claude+OR+GPT')
            for hit in hn.get('hits', []):
                hid = f"hn_{hit.get('objectID','')}"
                if hid in seen_ids:
                    continue
                title = (hit.get('title') or '').strip()
                stxt = re.sub(r'<[^>]+>', ' ', hit.get('story_text') or '').strip()
                if STORY_KW.search(title + ' ' + stxt):
                    h_url = hit.get('url') or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
                    items.append((
                        int(hit.get('points') or 0), 'story', hid, 'HackerNews',
                        f"{title} {stxt[:200]}".strip(), h_url, '',
                        'AI感染力/深度亲历故事: 必带 `--mode story`, 克制白描真实细节, 严禁鸡汤煽情词!'
                    ))
        except Exception:
            pass

        # 补充 DeepSeek 搜索索引抓取的近 7 天 Reddit 高赞真人 AI 故事 (绕开云机房直连 Reddit 404/429 限制)
        try:
            p_ds = ds_proc
            if p_ds is not None and p_ds.returncode == 0 and p_ds.stdout.strip():
                for r in json.loads(p_ds.stdout).get('results', []):
                    u_r = _ds_clean_url(r.get('url', ''))
                    uid_r = 'ds_' + re.sub(r'\W+', '', u_r)[-12:]
                    # 只收一手帖 (reddit 帖/v2ex 帖/HN/X) 且 3 天内有日期 (11-25 14:50, 防陈年旧帖混进 72h story 轨)
                    if DS_FIRSTHAND.match(u_r) and uid_r not in seen_ids and _ds_recent(r.get('published_time') or r.get('date') or ''):
                        items.append((
                            380, 'story', uid_r, ('V2EX精选' if 'v2ex.com' in u_r else 'Reddit精选' if 'reddit.com' in u_r else 'DS精选'),
                            f"{r.get('title','')} || {(r.get('content') or '')[:200].replace(chr(10),' ')}", u_r, '',
                            'AI感染力故事: 必带 `--mode story`, 写「有个外网老哥…」或直接写人干了啥 (禁「Reddit 一位网友」论坛搬运腔), 克制白描 1 个真实细节!'
                        ))
        except Exception:
            pass

    # 2b. 国内: V2EX 每日热议 (免鉴权) 里的程序员/AI/大厂职场真事 (2026-11-25 加)
    if kind in ('all', 'story'):
        try:
            v2_topics, v2_seen = [], set()
            for v2_u in ('https://www.v2ex.com/api/topics/hot.json',):  # 只用免鉴权 hot.json (11-25 14:23 删 latest), 不调 show.json
                try:
                    for t in _get(v2_u) or []:
                        if t.get('id') not in v2_seen:
                            v2_seen.add(t.get('id')); v2_topics.append(t)
                except Exception:
                    pass
            for t in v2_topics:
                vid = f"v2_{t.get('id','')}"
                title = (t.get('title') or '').strip()
                body = (t.get('content') or '').strip()
                flat = re.sub(r'\s+', ' ', body)[:200]  # 提出 f-string: <=3.11 不许 {} 内有反斜杠
                if vid in seen_ids or not v2ex_ok(t):
                    continue
                items.append((
                    int(t.get('replies') or 0) * 10, 'story', vid, f"V2EX/{(t.get('node') or {}).get('name','')}",
                    f"{title} || 摘录: {flat}", t.get('url', ''), '',
                    '国内真人故事/吃瓜: 原帖即一手单源, 直接 `--mode story` 写「有个老哥…」或直接写人干了啥 (禁「V2EX 一位老哥」论坛搬运腔), 不用等第二家信源; 白描原帖细节, 严禁编造!'
                ))
        except Exception:
            pass
        # 2c. X 行业内幕/吃瓜号近 48h 高互动长帖
        now_d = dt.datetime.now(dt.timezone.utc)
        for h in X_DRAMA:
            try:
                for s_ in (_get(f'https://api.fxtwitter.com/2/profile/{h}/statuses?count=15') or {}).get('results', []):
                    sid = str(s_.get('id', ''))
                    uid = f'x_{sid}'
                    if not sid or uid in seen_ids or s_.get('replying_to'):
                        continue
                    t_ = dt.datetime.strptime(s_['created_at'], '%a %b %d %H:%M:%S %z %Y')
                    txt = (s_.get('text') or '').strip()
                    if (now_d - t_).total_seconds() > 48 * 3600 or int(s_.get('views') or 0) < 20000 or len(txt) < 80:
                        continue
                    if STORY_KW.search(txt) and TECH_KW.search(txt):
                        items.append((
                            int(s_.get('likes') or 0), 'story', uid, f'@{h}', txt.replace('\n', ' ')[:240],
                            f"https://x.com/{h}/status/{sid}", '',
                            '科技圈真人抓马: 必带 `--mode story`, 回溯当事人一手原帖与 Bio 核身份, 用荒诞反转故事刀写!'
                        ))
            except Exception:
                pass

    # 3. X 搞笑 AI 视频 / 搞笑配图 / 纯文高赞比段子 / X 真人长故事
    if kind in ('all', 'video', 'image', 'joke', 'story'):
        now = dt.datetime.now(dt.timezone.utc)
        for h in X_HUMOR_AND_VIDEO:
            try:
                d = _get(f'https://api.fxtwitter.com/2/profile/{h}/statuses?count=15')
                for s in d.get('results', []):
                    sid = str(s.get('id', ''))
                    uid = f'x_{sid}'
                    if not sid or uid in seen_ids or s.get('replying_to'):
                        continue
                    t = dt.datetime.strptime(s['created_at'], '%a %b %d %H:%M:%S %z %Y')
                    if (now - t).total_seconds() > 36 * 3600:
                        continue
                    txt = (s.get('text') or '').strip()
                    q = s.get('quote') or {}
                    if not AI_KW.search(txt + ' ' + (q.get('text') or '')) and h not in ('AISafetyMemes', 'minchoi', 'ProperPrompter', 'CuriousRefuge'):
                        continue
                    views = int(s.get('views') or 0)
                    likes = int(s.get('likes') or 0)
                    if views < 5000:
                        continue
                    like_ratio = likes / max(views, 1)
                    media = s.get('media') or {}
                    q_media = (q.get('media') or {}) if q else {}
                    vids = (media.get('videos') or []) + (q_media.get('videos') or [])
                    photos = (media.get('photos') or []) + (q_media.get('photos') or [])
                    link = f"https://x.com/{h}/status/{sid}"

                    if vids and (views >= 15000 or like_ratio >= 0.018) and kind in ('all', 'video'):
                        v_url = vids[0].get('url') or vids[0].get('thumbnail_url') or ''
                        items.append((
                            likes, 'video', uid, f'@{h}', txt.replace('\n', ' ')[:180], link, v_url,
                            '搞笑AI视频: 强烈建议让用户「引用转发原视频帖」+ 1句≤35字冷幽默补刀 (--mode meme)'
                        ))
                    elif photos and like_ratio >= 0.02 and len(txt) <= 160 and kind in ('all', 'image'):
                        items.append((
                            likes, 'image', uid, f'@{h}', txt.replace('\n', ' ')[:180], link, photos[0].get('url', ''),
                            '搞笑AI图片: 核清图片笑点后写 1-2 句吐槽, 留意原图水印 (--mode meme)'
                        ))
                    elif not vids and not photos and like_ratio >= 0.022 and 15 <= len(txt) <= 200 and kind in ('all', 'joke'):
                        items.append((
                            likes, 'joke', uid, f'@{h}', txt.replace('\n', ' '), link, '',
                            '纯文高赞比段子: 借鉴反差结构本土化重写, 严禁逐字直译生硬英文梗 (--mode meme)'
                        ))
                    elif len(txt) >= 200 and likes >= 200 and STORY_KW.search(txt) and kind in ('all', 'story'):
                        items.append((
                            likes, 'story', uid, f'@{h}', txt.replace('\n', ' ')[:240], link, '',
                            'AI感染力真人故事: 必带 `--mode story`, 标明谁分享的经历, 克制白描 1 个真实细节!'
                        ))
            except Exception:
                pass

    items.sort(key=lambda x: x[0], reverse=True)
    return items


collect_memes = collect_viral


def mark_seen(uids, sp=None):
    """把 uid 追加进 meme_seen.txt (加锁, 保留末 2000 条)."""
    sp = Path(sp) if sp else hardrules.playbook_dir() / 'state' / 'meme_seen.txt'
    with file_lock(sp.with_suffix('.lock')):
        cur = sp.read_text(encoding='utf-8').split() if sp.exists() else []
        for u in uids:
            if u and u not in cur:
                cur.append(u)
        sp.write_text('\n'.join(cur[-2000:]) + '\n', encoding='utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=('all', 'video', 'image', 'joke', 'story'), default='all')
    ap.add_argument('limit', nargs='?', default='8')
    # 2026-11-25 14:50: 单跑只看不记 seen (之前每跑一次就把 8 条全记 seen, 把 story 池烧空);
    # 真消费时: pool_feed.py pop 自动记, 或交稿后 `meme_radar.py --mark-uid <uid>` 只记交掉那条; --mark = 旧行为 (列出的全记)
    ap.add_argument('--mark', action='store_true', help='把本次列出的候选全部记入 meme_seen.txt (旧默认行为)')
    ap.add_argument('--mark-uid', nargs='+', default=[], help='只把这些 uid 记入 meme_seen.txt 后退出 (交稿后用)')
    ns = ap.parse_args(argv)
    lim = int(ns.limit) if str(ns.limit).isdigit() else 8

    sp = hardrules.playbook_dir() / 'state' / 'meme_seen.txt'
    if ns.mark_uid:
        mark_seen(ns.mark_uid, sp)
        print(f'MARKED {len(ns.mark_uid)}')
        return 0
    seen = set(sp.read_text(encoding='utf-8').split()) if sp.exists() else set()
    all_items = collect_viral(seen, kind=ns.kind)

    # kind=all 时保证四类破圈素材均衡展示(不让单一高分榜霸屏)
    if ns.kind == 'all' and all_items:
        balanced = []
        for cat in ('video', 'image', 'joke', 'story'):
            cat_hits = [x for x in all_items if x[1] == cat][:2]
            balanced.extend(cat_hits)
        for x in all_items:
            if x not in balanced and len(balanced) < lim:
                balanced.append(x)
        picked = balanced[:lim]
    else:
        picked = all_items[:lim]

    if not picked:
        print(f'NO_MEME 暂无新的 [{ns.kind}] 破圈候选')
        return 0

    if ns.mark:
        mark_seen([it[2] for it in picked], sp)

    print(f'=== 破圈四合一候选 [kind={ns.kind}] ===')
    for idx, (sc, cat, uid, src, txt, link, m_url, tip) in enumerate(picked, start=1):
        m_str = f'\n    媒体直链: {m_url}' if m_url else ''
        print(f"[{idx}] 【{cat.upper()}】热度={sc} uid={uid} | {src}: {txt}\n    原帖链接: {link}{m_str}\n    写法指引: {tip}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
