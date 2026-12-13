#!/usr/bin/env python3
"""每天 9:30（北京时间）的「AI 工具 + 羊毛」早报（2026-12-09 按 Qianwen 要求新增）。

一、GitHub 日榜（trending?since=daily）里一天涨星 ≥ MIN_STARS、和 AI 相关的仓库，附一句话中文介绍。
二、最近 24 小时的 AI 羊毛：API 赠金、免费额度、付费会员免费试用、学生优惠、黑客松送 credits 等。
   来源：官方开发者账号的 X 帖（fxtwitter）、她的热点池、V2EX、Hacker News。
结果开成一条 issue（标签 tools-daily），手机上 GitHub App 会推送。

只在北京时间 9:30 以后、当天还没报过时才真正跑（workflow_run 兜底触发时会先检查这个）。
手动测试：FORCE=1 python tools_daily.py
"""
import html, json, os, re, sys, time, urllib.parse, urllib.request, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state" / "tools_daily.json"
POOL = ROOT / "hotpool" / "x_playbook" / "state" / "topic_pool.jsonl"
CFG = json.loads((ROOT / "config" / "settings.json").read_text())
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
MIN_STARS = 500
NOW = datetime.now(timezone.utc)
BJ = NOW + timedelta(hours=8)
TODAY = BJ.strftime("%Y-%m-%d")
# 2026-12-13 起一天两档：9:30 早报、21:30 晚报
IS_PM = BJ.hour * 60 + BJ.minute >= 21 * 60 + 25
SLOT = TODAY + ("-pm" if IS_PM else "")
KIND = "晚报" if IS_PM else "早报"

# 发羊毛最多的官方 / 平台账号
FREEBIE_ACCOUNTS = [
    "OpenAIDevs", "OpenAI", "AnthropicAI", "claudeai", "GoogleAIStudio", "GoogleDeepMind", "OfficialLoganK",
    "googledevs", "deepseek_ai", "Alibaba_Qwen", "Kimi_Moonshot", "Zai_org", "xai", "MistralAI",
    "OpenRouterAI", "cursor_ai", "windsurf", "perplexity_ai", "huggingface", "GroqInc", "togethercompute",
    "replicate", "vercel", "github",
]
FREEBIE_RE = re.compile(
    r"(?i)(free credits?|\$\d+[kK]? (in )?(api )?credits?|credits? (for|to) (every|all)|free (tier|trial|month|access|usage)"
    r"|for free|giveaway|hackathon|students? (get|free|discount)|promo code|coupon|limited.time|double (the )?(limits|usage)"
    r"|赠金|免费额度|白嫖|薅羊毛|羊毛|送\s*\$?\d+|免费送|限免|免费用|免费试用|学生优惠|优惠码|兑换码|代金券|黑客松)")


def get(url, headers=None, data=None, timeout=20, raw=False):
    h = {"User-Agent": UA}
    h.update(headers or {})
    for i in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h, data=data), timeout=timeout) as r:
                b = r.read().decode("utf-8", "replace")
                return b if raw else json.loads(b)
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2)
    raise err


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:  # noqa: BLE001
        return {"last_date": "", "repos": {}, "freebies": {}}


def save_state(s):
    cut = (BJ - timedelta(days=30)).strftime("%Y-%m-%d")
    for k in ("repos", "freebies"):
        s[k] = {u: d for u, d in s[k].items() if d >= cut}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1))


# ---------- 一、GitHub 日榜 ----------
def trending():
    out = []
    for lang in ("", "python", "typescript", "javascript", "rust", "go", "jupyter-notebook"):
        try:
            h = get(f"https://github.com/trending/{lang}?since=daily", raw=True)
        except Exception as e:  # noqa: BLE001
            print("[warn] trending", lang, e)
            continue
        for a in h.split('<article class="Box-row"')[1:]:
            m = re.search(r'<h2 class="h3 lh-condensed">\s*<a[^>]*href="/([^"]+)"', a)
            st = re.search(r"([\d,]+) stars? today", a)
            if not m or not st:
                continue
            d = re.search(r'<p class="col-9[^"]*">\s*(.*?)\s*</p>', a, re.S)
            tot = re.search(r'href="/[^"]+/stargazers"[^>]*>.*?</svg>\s*([\d,]+)', a, re.S)
            lg = re.search(r'itemprop="programmingLanguage">([^<]+)<', a)
            out.append({
                "repo": m.group(1).strip(),
                "today": int(st.group(1).replace(",", "")),
                "total": int(tot.group(1).replace(",", "")) if tot else 0,
                "desc": html.unescape(re.sub(r"<[^>]+>", "", d.group(1))).strip() if d else "",
                "lang": lg.group(1).strip() if lg else "",
            })
        time.sleep(1)
    best = {}
    for r in out:
        if r["repo"] not in best or r["today"] > best[r["repo"]]["today"]:
            best[r["repo"]] = r
    return sorted((r for r in best.values() if r["today"] >= MIN_STARS), key=lambda r: -r["today"])


# ---------- 二、羊毛 ----------
def x_freebies():
    out = []
    for acc in FREEBIE_ACCOUNTS:
        try:
            d = get(f"https://api.fxtwitter.com/2/profile/{acc}/statuses")
        except Exception:  # noqa: BLE001
            continue
        for p in d.get("results") or []:
            try:
                t = datetime.fromtimestamp(int(p.get("created_timestamp")), timezone.utc)
            except Exception:  # noqa: BLE001
                continue
            if NOW - t > timedelta(hours=26):
                continue
            txt = p.get("text") or ""
            q = (p.get("quote") or {}).get("text") or ""
            if FREEBIE_RE.search(txt + " " + q):
                out.append({"src": f"X @{acc}", "url": p.get("url"), "text": (txt + ("\n[引用] " + q if q else ""))[:700]})
        time.sleep(0.5)
    return out


def pool_freebies():
    out = []
    try:
        lines = POOL.read_text().splitlines()[-400:]
    except Exception:  # noqa: BLE001
        return out
    for ln in lines:
        try:
            it = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        txt = it.get("source_text") or it.get("title") or ""
        if it.get("url") and FREEBIE_RE.search(txt):
            out.append({"src": f"X {it.get('author', '')}", "url": it["url"], "text": txt[:700]})
    return out


def v2ex_freebies():
    out, cut = [], NOW - timedelta(hours=30)
    for q in ("赠金", "免费额度", "API 额度 送", "credits 免费", "白嫖 AI", "学生 免费 AI"):
        try:
            d = get("https://www.sov2ex.com/api/search?size=10&sort=created&q=" + urllib.parse.quote(q))
        except Exception:  # noqa: BLE001
            continue
        for h in d.get("hits") or []:
            s = h.get("_source") or {}
            try:
                t = datetime.strptime(s.get("created", "")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                continue
            if t < cut:
                continue
            out.append({"src": "V2EX", "url": f"https://www.v2ex.com/t/{h.get('_id')}",
                        "text": (s.get("title", "") + "\n" + (s.get("content") or ""))[:700]})
        time.sleep(1)
    return out


def hn_freebies():
    out, since = [], int((NOW - timedelta(hours=30)).timestamp())
    for q in ("free credits", "API credits", "free tier", "free for students"):
        u = ("https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=20&query=" + urllib.parse.quote(q)
             + "&numericFilters=" + urllib.parse.quote(f"created_at_i>{since}"))
        try:
            d = get(u)
        except Exception:  # noqa: BLE001
            continue
        for h in d.get("hits") or []:
            if (h.get("points") or 0) < 5:
                continue
            out.append({"src": "Hacker News", "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
                        "text": h.get("title", "") + "\n" + re.sub(r"<[^>]+>", " ", h.get("story_text") or "")[:500]})
    return out


# 2026-12-13 Qianwen 加的论坛：Linux DO 福利羊毛区和日榜、NodeSeek（RSS，用 curl 读，urllib 会被 Cloudflare 拦）
def _rss_items(url):
    import subprocess
    from email.utils import parsedate_to_datetime
    xml = ""
    for _ in range(2):
        xml = subprocess.run(["curl", "-s", "-m", "20", "-A", UA, url], capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
        if "<rss" in xml[:500]:
            break
        time.sleep(5)
    out = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(n):
            m = re.search(rf"<{n}>(.*?)</{n}>", it, re.S)
            v = re.sub(r"^<!\[CDATA\[|\]\]>$", "", (m.group(1) if m else "").strip())
            return html.unescape(v).strip()
        try:
            t = parsedate_to_datetime(tag("pubDate"))
        except Exception:  # noqa: BLE001
            continue
        out.append({"title": tag("title"), "url": tag("link"), "t": t,
                    "body": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tag("description")))[:500]})
    return out


def forum_freebies():
    out, cut = [], NOW - timedelta(hours=30)
    for url, src, need_kw in (("https://linux.do/c/welfare/36.rss", "Linux DO 福利羊毛", False),
                              ("https://linux.do/top.rss?period=daily", "Linux DO 日榜", True),
                              ("https://rss.nodeseek.com/", "NodeSeek", True)):
        try:
            items = _rss_items(url)
        except Exception as e:  # noqa: BLE001
            print("[warn]", src, e)
            continue
        for it in items:
            if it["t"] < cut or not it["url"]:
                continue
            txt = it["title"] + "\n" + it["body"]
            if need_kw and not FREEBIE_RE.search(txt):
                continue
            out.append({"src": src, "url": it["url"], "text": txt[:700]})
        time.sleep(2)
    return out


# ---------- 模型 ----------
def llm(system, user):
    key = os.environ.get("OPENCODE_KEY")
    if not key:
        return None
    body = json.dumps({"model": CFG["model"], "temperature": 0.2, "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
    try:
        d = get(CFG["api_url"], data=body, timeout=180, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json", "x-opencode-session": str(uuid.uuid4())})
        m = re.search(r"\{.*\}", d["choices"][0]["message"]["content"], re.S)
        return json.loads(m.group(0))
    except Exception as e:  # noqa: BLE001
        print("[warn] 模型调用失败", e)
        return None


SYS_REPO = """你帮一位写 AI 资讯的中文博主筛 GitHub 日榜。输入是仓库列表（repo、今日涨星、描述、语言）。
只保留和 AI 有关的仓库：大模型、Agent、AI 编程工具、MCP、提示词、RAG、AI 应用、模型推理和训练、AI 绘图视频语音等。和 AI 无关的（普通前端框架、游戏、面试题、普通工具）一律去掉。
对保留的每个仓库写一句中文介绍（20 到 45 字），说清它是干什么的、谁会用得上，只依据输入里的描述，不要编功能，不要夸张。句子完整自然，不要翻译腔，agent 不要写成“智能体”。
只输出 JSON：{"keep":[{"repo":"owner/name","intro":"……"}]}"""

SYS_FREE = """你帮一位写 AI 资讯的中文博主找“能薅的 AI 羊毛”。输入是最近 24 小时的帖子候选（来源、链接、原文）。
只保留普通用户或开发者现在真的能领、能用的 AI 相关福利：API 赠金或免费 credits、免费额度或额度翻倍、付费会员免费试用或打折、学生优惠、报名就送 credits 的活动或黑客松、新模型限时免费等。
去掉：中转站或代理拉人头的广告和邀请返利链接、非 AI 的福利（音乐会员、银行开户等）、个人小站或独立开发者小产品的注册送积分（除非送的是大厂模型的 API 额度、金额有意义）、只有前几名才有的比赛奖金、已经结束的活动、纯新闻评论、同一件事的重复条目（保留最一手的那条）。
对每条写：title（12 到 25 字，说清谁家送什么）、how（25 到 60 字：谁能领、怎么领、截止时间，原文没写的就写“原文没写截止时间”，不能编）。句子完整自然，不要翻译腔。
只输出 JSON：{"keep":[{"url":"原样照抄输入里的链接","title":"……","how":"……"}]}"""


def main():
    force = os.environ.get("FORCE") == "1"
    st = load_state()
    if not force:
        if BJ.hour * 60 + BJ.minute < 9 * 60 + 25:
            print("还没到北京时间 9:30"); return
        if st.get("last_date") == SLOT:
            print("这一档已经报过了"); return

    # 一、仓库
    repos = [r for r in trending() if r["repo"] not in st["repos"]]
    picked = []
    if repos:
        res = llm(SYS_REPO, json.dumps(repos, ensure_ascii=False))
        if res is None:  # 模型挂了就退回关键词
            kw = re.compile(r"(?i)\b(ai|llm|gpt|agents?|claude|codex|mcp|rag|model|diffusion|prompt|copilot|gemini|deepseek|qwen|inference)\b")
            res = {"keep": [{"repo": r["repo"], "intro": r["desc"]} for r in repos if kw.search(r["desc"] + " " + r["repo"])]}
        info = {r["repo"]: r for r in repos}
        for k in res.get("keep") or []:
            if k.get("repo") in info:
                picked.append({**info[k["repo"]], "intro": k.get("intro", "")})
        picked.sort(key=lambda r: -r["today"])

    # 二、羊毛
    cands, seen_u = [], set()
    for c in x_freebies() + pool_freebies() + v2ex_freebies() + hn_freebies() + forum_freebies():
        if c["url"] and c["url"] not in seen_u and c["url"] not in st["freebies"]:
            seen_u.add(c["url"]); cands.append(c)
    print(f"仓库候选 {len(repos)}，入选 {len(picked)}；羊毛候选 {len(cands)}")
    free = []
    if cands:
        res = llm(SYS_FREE, json.dumps(cands[:60], ensure_ascii=False)) or {"keep": []}
        srcs = {c["url"]: c["src"] for c in cands}
        free = [{**k, "src": srcs[k["url"]]} for k in res.get("keep") or [] if k.get("url") in srcs]

    # 开 issue
    parts = [f"## 🛠️ GitHub AI 新工具（日榜里一天涨星 ≥ {MIN_STARS}）\n"]
    if picked:
        for i, r in enumerate(picked, 1):
            parts.append(f"{i}. **{r['repo']}** · 今天 +{r['today']:,} 星 · 共 {r['total']:,} 星{' · ' + r['lang'] if r['lang'] else ''}\n"
                         f"   {r['intro']}\n   https://github.com/{r['repo']}")
    else:
        parts.append("今天没有达标的新仓库。")
    parts.append("\n## 🐑 AI 羊毛（最近 24 小时）\n")
    if free:
        for i, f in enumerate(free, 1):
            parts.append(f"{i}. **{f['title']}**（{f['src']}）\n   {f['how']}\n   {f['url']}")
    else:
        parts.append("今天没找到新的羊毛。")
    body = "\n".join(parts) + "\n\n---\n来源：GitHub Trending、官方账号 X 帖、热点池、V2EX、Hacker News、Linux DO、NodeSeek。已经报过的不会重复报。"
    title = f"🛠️ AI 工具和羊毛{KIND} {BJ.strftime('%m-%d')}（仓库 {len(picked)} 个，羊毛 {len(free)} 条）"

    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if token and repo and not os.environ.get("DRY_RUN"):
        owner = repo.split("/")[0]
        r = get(f"https://api.github.com/repos/{repo}/issues", headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            data=json.dumps({"title": title, "body": body, "labels": ["tools-daily"], "assignees": [owner]}).encode())
        print("已开 issue:", r.get("html_url"))
    else:
        print(title + "\n\n" + body)
        if os.environ.get("DRY_RUN"):
            return
    for r in picked:
        st["repos"][r["repo"]] = TODAY
    for c in cands:  # 看过的候选都记下，免得明天重复送审
        st["freebies"][c["url"]] = TODAY
    st["last_date"] = SLOT
    save_state(st)


if __name__ == "__main__":
    main()
