#!/usr/bin/env python3
"""上游一手信号差值雷达 (比中文圈早 30-90 分钟抓新模型灰测、单价变动与官方宕机黄灯):
1. OpenRouter /api/v1/models 新模型上架或单价变更 diff (免 Key);
2. OpenAI Codex models.json 与 Claude Code 最新 Release 版本 diff;
3. OpenAI / Anthropic 官方 Status RSS 近 90 分钟新故障告警 (订阅党刚需避坑帖!);
4. OpenAI / Cursor 官方论坛日榜维权与锁帖热帖 (2026-11-25 加, 卡卡 7 万浏览帖同源);
5. 官方公告/博客新文: DeepSeek、MiniMax、智谱、Anthropic、OpenAI、Google、DeepMind、Qwen (2026-12-11 加).
"""
import email.utils, json, re, sys, time, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import atomic_write_text, file_lock


def _fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'hark-doc-radar/3.0'})
    return urllib.request.urlopen(req, timeout=20).read().decode('utf-8', errors='replace')


FETCH_TEXT_FN = _fetch

# ---- 分级定分 (2026-11-25 16:33 用户拍板第四轮, 取代 pool_feed 统一 DOC_SCORE=20000) ----
SCORE_TOP = 25000          # Codex 目录新增 / 官方故障黄灯 / 主流大厂 OpenRouter 上架·改价
SCORE_MINOR_OR = 1000      # 非主流小厂 OpenRouter 上架·改价
FORUM_SCORE_CAP = 15000    # 论坛维权热帖: min(CAP, posts_count*PER_POST + views*PER_VIEW + (CLOSED_BONUS if closed))
FORUM_PER_POST = 120
FORUM_PER_VIEW = 2
FORUM_CLOSED_BONUS = 5000
MINOR_OR_CAP = 6           # 小厂上架/改价每轮最多报几条, 防刷屏
MAINSTREAM_OR_PREFIXES = ('openai/', 'anthropic/', 'google/', 'deepseek/', 'qwen/', 'x-ai/', 'moonshotai/', 'moonshot')


class Signal(str):
    """仍是原来的信号字符串 (向后兼容), 额外带 .score."""
    def __new__(cls, text, score):
        o = super().__new__(cls, text)
        o.score = score
        return o


def is_mainstream_or(model_id):
    return (model_id or '').lower().lstrip('~').startswith(MAINSTREAM_OR_PREFIXES)


def openrouter_score(model_id):
    return SCORE_TOP if is_mainstream_or(model_id) else SCORE_MINOR_OR


def forum_score(t):
    """Discourse topic JSON: posts_count / views / closed, 拿不到当 0."""
    def _n(k):
        try:
            return float(t.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    return min(FORUM_SCORE_CAP, _n('posts_count') * FORUM_PER_POST + _n('views') * FORUM_PER_VIEW + (FORUM_CLOSED_BONUS if t.get('closed') else 0))


def signal_score(sig):
    """带 .score 的直接取; 纯字符串 (旧调用方) 按标签解析兜底."""
    if getattr(sig, 'score', None) is not None:
        return sig.score
    tag = (re.match(r'\[([^\]]+)\]', sig or '') or [None, ''])[1]
    if tag.startswith('OpenRouter'):
        m = re.search(r'\]\s*([\w.\-~]+/[\w.\-:]+)', sig)
        return openrouter_score(m.group(1) if m else '')
    if '论坛' in tag:
        v = re.search(r'浏览 (\d+)', sig); c = re.search(r'回帖 (\d+)', sig)
        return forum_score({'views': v.group(1) if v else 0, 'posts_count': c.group(1) if c else 0, 'closed': '锁帖' in tag})
    return SCORE_TOP


def scan_signals(state_dir=None, now_ts=None, dry_run=False):
    """dry_run=True: 只读快照/seen, 不覆写任何状态文件."""
    st = Path(state_dir) if state_dir else (hardrules.playbook_dir() / 'state')
    st.mkdir(parents=True, exist_ok=True)
    now = now_ts if now_ts is not None else time.time()
    signals = []

    with file_lock(st / 'doc_radar.lock'):
        # 1. OpenRouter 模型列表与价格 diff
        try:
            or_data = json.loads(FETCH_TEXT_FN('https://openrouter.ai/api/v1/models')).get('data', [])
            cur_map = {}
            for m in or_data:
                mid = m.get('id', '')
                pr = m.get('pricing') or {}
                if mid:
                    cur_map[mid] = f"{pr.get('prompt','')}/{pr.get('completion','')}"
            or_snap = st / 'openrouter_models.json'
            if or_snap.exists() and cur_map:
                old_map = json.loads(or_snap.read_text(encoding='utf-8'))
                added = sorted(set(cur_map) - set(old_map), key=lambda k: (not is_mainstream_or(k), k))
                changed = sorted((k for k in set(cur_map) & set(old_map) if cur_map[k] != old_map[k]), key=lambda k: (not is_mainstream_or(k), k))
                minor_n = 0
                # 每个模型一条 (各自 URL, 入池 id 不撞), 主流大厂 25000 / 小厂 1000 且限条数
                for k in added[:12]:
                    if not is_mainstream_or(k):
                        minor_n += 1
                        if minor_n > MINOR_OR_CAP:
                            continue
                    signals.append(Signal(f"[OpenRouter新模型上架] {k} | https://openrouter.ai/{k}", openrouter_score(k)))
                for k in changed:
                    if not is_mainstream_or(k):
                        minor_n += 1
                        if minor_n > MINOR_OR_CAP:
                            continue
                    signals.append(Signal(f"[OpenRouter价格变动] {k}: {old_map[k]} -> {cur_map[k]} | https://openrouter.ai/{k}", openrouter_score(k)))
            if cur_map and not dry_run:
                atomic_write_text(or_snap, json.dumps(cur_map, ensure_ascii=False))
        except Exception:
            pass

        # 2. Codex 官方模型目录 diff
        try:
            raw_cx = FETCH_TEXT_FN('https://raw.githubusercontent.com/openai/codex/main/codex-rs/models-manager/models.json')
            cx_ids = sorted(set(re.findall(r'"((?:gpt|o\d)[0-9a-z.\-]+)"', raw_cx)))
            cx_snap = st / 'codex_models.txt'
            if cx_snap.exists() and cx_ids:
                old_cx = set(cx_snap.read_text(encoding='utf-8').split())
                new_cx = [x for x in cx_ids if x not in old_cx]
                if new_cx:
                    signals.append(Signal(f"[Codex目录新增模型] {', '.join(new_cx)} | https://github.com/openai/codex/blob/main/codex-rs/models-manager/models.json", SCORE_TOP))
            if cx_ids and not dry_run:
                atomic_write_text(cx_snap, '\n'.join(cx_ids) + '\n')
        except Exception:
            pass

        # 3. 官方故障 Status RSS (近 90 分钟突发故障)
        seen_inc_p = st / 'status_incidents_seen.txt'
        old_lines = [x for x in seen_inc_p.read_text(encoding='utf-8').splitlines() if x.strip()] if seen_inc_p.exists() else []
        seen_inc = set(old_lines)
        new_seen = list(dict.fromkeys(old_lines))  # 保留原文件顺序, 截尾时丢最旧的
        orig_len = len(new_seen)
        for vendor, rss_url in (
            ('OpenAI', 'https://status.openai.com/history.rss'),
            ('Anthropic', 'https://status.anthropic.com/history.rss'),
            ('DeepSeek', 'https://status.deepseek.com/history.rss'),  # 2026-12-11 对标 LeoChenX 补
        ):
            try:
                xml_txt = FETCH_TEXT_FN(rss_url)
                root = ET.fromstring(xml_txt)
                for item in root.findall('./channel/item')[:5]:
                    title = (item.findtext('title') or '').strip()
                    link = (item.findtext('link') or rss_url).strip()
                    pub = (item.findtext('pubDate') or '').strip()
                    guid = (item.findtext('guid') or link).strip()
                    if guid in seen_inc or not pub:
                        continue
                    pts = email.utils.mktime_tz(email.utils.parsedate_tz(pub))
                    if 0 <= now - pts <= 90 * 60:
                        signals.append(Signal(f"[{vendor}官方故障黄灯] {title} | {link}", SCORE_TOP))
                        seen_inc.add(guid)
                        new_seen.append(guid)
            except Exception:
                pass
        if len(new_seen) > orig_len and not dry_run:  # 原写法 add+append 同步, != 恒 False, 新 guid 永不落盘
            atomic_write_text(seen_inc_p, '\n'.join(new_seen[-500:]) + '\n')

        # 4. OpenAI / Cursor 官方论坛日榜 (老用户维权、锁帖大瓜; 免鉴权公开 JSON)
        seen_fp = st / 'forum_topics_seen.txt'
        seen_f = set(seen_fp.read_text(encoding='utf-8').split()) if seen_fp.exists() else set()
        add_f = []
        for vendor, base in (('OpenAI论坛', 'https://community.openai.com'), ('Cursor论坛', 'https://forum.cursor.com')):
            try:
                for t in forum_hot(json.loads(FETCH_TEXT_FN(f'{base}/top.json?period=daily'))):
                    key = f"{base}:{t['id']}"
                    if key in seen_f:
                        continue
                    lock = ' [已被官方锁帖]' if t.get('closed') else ''
                    signals.append(Signal(f"[{vendor}维权热帖{lock}] {t.get('title','')} (浏览 {t.get('views',0)}, 回帖 {t.get('posts_count',0)}) | {base}/t/{t.get('slug','')}/{t['id']}", forum_score(t)))
                    add_f.append(key)
            except Exception:
                pass
        if add_f and not dry_run:
            atomic_write_text(seen_fp, '\n'.join((list(seen_f) + add_f)[-1000:]) + '\n')

        # 5. 官方公告/博客/更新日志新文章 (2026-12-11 对标 LeoChenX 补: 国产厂官网 + 大厂博客)
        signals.extend(official_pages(st, now, dry_run))

    return signals


SCORE_OFFICIAL = 20000
OFFICIAL_RSS = (
    ('OpenAI官网新文', 'https://openai.com/news/rss.xml'),
    ('Google AI博客', 'https://blog.google/innovation-and-ai/technology/ai/rss/'),
    ('DeepMind博客', 'https://deepmind.google/blog/rss.xml'),
    ('Qwen官方博客', 'https://qwenlm.github.io/blog/index.xml'),
)
# (标签, 页面, 取链接的正则, 链接前缀); 首次见到某个源只记底, 不报, 防刷屏
OFFICIAL_DIFF = (
    ('DeepSeek官方公告', 'https://api-docs.deepseek.com/updates', r'href="(/news/news\d+/?)"', 'https://api-docs.deepseek.com'),
    ('MiniMax官方新闻', 'https://www.minimax.io/news', r'href="(/news/[\w-]+)"', 'https://www.minimax.io'),
    ('智谱更新日志', 'https://docs.bigmodel.cn/cn/update/new-releases', r'(20\d\d-\d\d-\d\d)', None),
    ('Anthropic官网新文', 'https://www.anthropic.com/sitemap.xml', r'<loc>(https://www\.anthropic\.com/(?:news|research|engineering)/[^<]+)</loc>', ''),
)


def official_pages(st, now, dry_run=False):
    out = []
    sp = st / 'official_pages_seen.json'
    try:
        seen = json.loads(sp.read_text(encoding='utf-8')) if sp.exists() else {}
    except Exception:
        seen = {}
    changed = False
    for tag, url in OFFICIAL_RSS:
        try:
            root = ET.fromstring(FETCH_TEXT_FN(url))
            old = set(seen.get(tag, []))
            items = root.findall('./channel/item')[:20]
            cur = []
            for it in items:
                link = (it.findtext('link') or '').strip()
                title = (it.findtext('title') or '').strip()
                pub = (it.findtext('pubDate') or '').strip()
                if not link:
                    continue
                cur.append(link)
                if tag not in seen or link in old or not pub:
                    continue
                try:
                    pts = email.utils.mktime_tz(email.utils.parsedate_tz(pub))
                except Exception:
                    continue
                if 0 <= now - pts <= 6 * 3600:
                    out.append(Signal(f"[{tag}] {title} | {link}", SCORE_OFFICIAL))
            seen[tag] = list(dict.fromkeys(cur + list(old)))[:200]
            changed = True
        except Exception:
            pass
    for tag, url, pat, base in OFFICIAL_DIFF:
        try:
            found = list(dict.fromkeys(re.findall(pat, FETCH_TEXT_FN(url))))
            if not found:
                continue
            old = set(seen.get(tag, []))
            if tag in seen:
                new = [x for x in found if x not in old][:5]
                for x in new:
                    link = url if base is None else (base + x if base else x)
                    label = f'新条目 {x}' if base is None else x.rstrip('/').rsplit('/', 1)[-1]
                    out.append(Signal(f"[{tag}] {label} | {link}", SCORE_OFFICIAL))
            seen[tag] = list(dict.fromkeys(found + list(old)))[:3000]
            changed = True
        except Exception:
            pass
    if changed and not dry_run:
        atomic_write_text(sp, json.dumps(seen, ensure_ascii=False))
    return out


FORUM_KW = re.compile(r'(usage|limit|quota|allowance|credit|ban|banned|suspend|nerf|dumb|downgrad|legacy|retire|deprecat|remov|refund|bill|charg|price|bug|broken|lock|额度|封号|降智|下架|退款|扣费)', re.I)


def forum_hot(data):
    """论坛日榜筛选: 高互动 (回帖>=10 或浏览>=300) 且涉及额度/封号/降智/下架/扣费/Bug, 或已被官方锁帖."""
    out = []
    for t in (data.get('topic_list') or {}).get('topics', []):
        if not t.get('id'):
            continue
        hot = (t.get('posts_count') or 0) >= 10 or (t.get('views') or 0) >= 300
        if hot and (FORUM_KW.search(t.get('title') or '') or t.get('closed')):  # 2026-11-28: 锁帖也要够热, 去掉几十浏览的小帖
            out.append(t)
    return out


def main():
    sigs = scan_signals(dry_run='--dry-run' in sys.argv[1:])
    if not sigs:
        print('NO_DOC_SIGNAL 暂无新模型目录变动或官方故障')
        return 0
    print('=== 上游一手异动信号 (3.7倍高转发选题源, 建议用 `--angle doc_dig` 或 `user_pitfall`) ===')
    for s in sigs:
        print(f'- ({signal_score(s):.0f}分)', s)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
