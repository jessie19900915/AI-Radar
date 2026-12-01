"""AI 热点雷达：拉 X 新帖 -> DeepSeek 判断 -> 有货就开 issue 指派给仓库主人。"""
import json
import os
import re
import sys
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
UA = "ai-radar/1.0"
NOW = datetime.now(timezone.utc)


def path(*p):
    return os.path.join(ROOT, *p)


def read_list(name):
    out = []
    with open(path("config", name), encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip().lstrip("@")
            if line:
                out.append(line)
    return out


def get_json(url, headers=None, data=None, timeout=15, tries=2):
    h = {"User-Agent": UA}
    h.update(headers or {})
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h, data=data)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1)
    raise last


def fetch_posts(handle, pages=1):
    posts, cursor = [], None
    for _ in range(pages):
        url = f"https://api.fxtwitter.com/2/profile/{handle}/statuses"
        if cursor:
            url += "?cursor=" + urllib.parse.quote(cursor)
        try:
            d = get_json(url)
        except Exception:  # noqa: BLE001
            if posts:
                break  # 翻页失败就用已经拿到的
            raise
        posts += d.get("results") or []
        cursor = (d.get("cursor") or {}).get("bottom")
        if not cursor:
            break
    return posts


def safe_fetch(handle, pages=1):
    last = None
    for i in range(2):
        try:
            posts = fetch_posts(handle, pages)
            if posts:
                return handle, posts
            last = "返回 0 条"
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2)
    print(f"[warn] 拉取 @{handle} 失败: {last}")
    return handle, []


def created(p):
    ts = p.get("created_timestamp")
    if ts:
        return datetime.fromtimestamp(ts, timezone.utc)
    return datetime.strptime(p["created_at"], "%a %b %d %H:%M:%S %z %Y")


def is_own(p, handle, include_reposts):
    if p.get("reposted_by") and not include_reposts:
        return False
    author = (p.get("author") or {}).get("screen_name", "").lower()
    if not p.get("reposted_by") and author != handle.lower():
        return False
    rt = p.get("replying_to")
    if rt and rt.get("screen_name", "").lower() != handle.lower():
        return False  # 回复别人的帖子不算
    return True


def full_text(p):
    t = p.get("text") or ""
    q = p.get("quote")
    if q:
        t += f"\n[引用 @{(q.get('author') or {}).get('screen_name')}]: {(q.get('text') or '')[:300]}"
    return t


def main():
    cfg = json.load(open(path("config", "settings.json"), encoding="utf-8"))
    rules = open(path("config", "rules.md"), encoding="utf-8").read()
    sources, peers = read_list("sources.txt"), read_list("peers.txt")
    state_file = path("state", "seen.json")
    state = json.load(open(state_file, encoding="utf-8"))
    seen = set(state.get("seen") or [])

    override = os.environ.get("LOOKBACK_HOURS", "").strip()
    if override:
        since = NOW - timedelta(hours=float(override))
        seen_filter = False  # 手动测试：按时间窗口看，不管看没看过
    elif state.get("last_run"):
        # 往回多看 3 小时：某个号这轮没拉到，下轮还能补上；看过的帖子靠 seen 去重
        since = min(datetime.fromisoformat(state["last_run"]), NOW - timedelta(hours=3))
        seen_filter = True
    else:
        since = NOW - timedelta(hours=cfg["first_run_lookback_hours"])
        seen_filter = True
    print(f"本轮看 {since.isoformat()} 之后的新帖")

    t0 = time.time()
    with ThreadPoolExecutor(3) as ex:
        mine_f = ex.submit(safe_fetch, cfg["my_handle"], 2)
        src_res = list(ex.map(safe_fetch, sources))
        peer_res = list(ex.map(safe_fetch, peers))
        _, mine = mine_f.result()
    print(f"拉取耗时 {time.time() - t0:.0f} 秒")

    cands, new_ids = [], []
    for handle, posts in src_res:
        for p in posts:
            pid = p["id"]
            new_ids.append(pid)
            if not is_own(p, handle, cfg.get("include_reposts")):
                continue
            if created(p) <= since or (seen_filter and pid in seen):
                continue
            age_h = max((NOW - created(p)).total_seconds() / 3600, 0.25)
            views = p.get("views") or 0
            cands.append({
                "id": pid,
                "account": handle,
                "url": p["url"],
                "posted_utc": created(p).strftime("%m-%d %H:%M"),
                "age_hours": round(age_h, 1),
                "views": views,
                "likes": p.get("likes", 0),
                "reposts": p.get("reposts", 0),
                "views_per_hour": int(views / age_h),
                "text": full_text(p)[:700],
            })
    print("各号拉到的帖子数：", ", ".join(f"{h}={len(p)}" for h, p in src_res))
    floor = cfg.get("min_views_per_hour", 0)
    cands = [c for c in cands if c["views_per_hour"] >= floor]
    ai_only = {k.lower() for k in cfg.get("ai_only_accounts", [])}
    ai_re = re.compile(cfg.get("ai_keywords_regex", r"(?i)\bAI\b"))
    cands = [c for c in cands if c["account"].lower() not in ai_only or ai_re.search(c["text"])]
    strict = {k.lower() for k in cfg.get("ai_strict_accounts", [])}
    strict_re = re.compile(cfg.get("ai_strict_regex", r"(?i)\bAI\b"))
    cands = [c for c in cands if c["account"].lower() not in strict or strict_re.search(c["text"])]
    cands.sort(key=lambda c: c["views_per_hour"], reverse=True)
    caps = {k.lower(): v for k, v in cfg.get("per_account_cap", {}).items()}
    kept, count = [], {}
    for c in cands:
        a = c["account"].lower()
        count[a] = count.get(a, 0) + 1
        if a in caps and count[a] > caps[a]:
            continue
        kept.append(c)
    cands = kept[: cfg["max_candidates"]]
    print(f"新帖候选 {len(cands)} 条")

    peer_cut = NOW - timedelta(hours=cfg["peer_lookback_hours"])
    peer_lines = []
    for handle, posts in peer_res:
        for p in posts:
            if created(p) > peer_cut:
                peer_lines.append(f"@{handle}: {full_text(p)[:200]}".replace("\n", " "))
    mine_lines = [full_text(p)[:200].replace("\n", " ") for p in mine
                  if not p.get("reposted_by")][:30]

    picks = []
    if cands:
        picks = judge(cfg, rules, cands, peer_lines, mine_lines)
    by_id = {c["id"]: c for c in cands}
    picks = [p for p in picks if str(p.get("id")) in by_id][: cfg["max_picks"]]
    print(f"选中 {len(picks)} 条")

    if cands:
        open_list_issue(cands, {str(p["id"]): p for p in picks})

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"候选 {len(cands)} 条，选中 {len(picks)} 条\n\n")
            for c in cands[:10]:
                f.write(f"- @{c['account']} {c['views_per_hour']}/h {c['url']}\n")

    if not override:
        seen.update(new_ids)
        state = {"last_run": NOW.isoformat(), "seen": list(seen)[-4000:]}
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)


def judge(cfg, rules, cands, peer_lines, mine_lines):
    key = os.environ.get("OPENCODE_KEY")
    if not key:
        sys.exit("缺少 OPENCODE_KEY：请在仓库 Settings → Secrets → Actions 里添加")
    system = rules.replace("{max_picks}", str(cfg["max_picks"]))
    user = (
        "## 新帖候选（JSON）\n" + json.dumps(cands, ensure_ascii=False)
        + "\n\n## 同行最近 " + str(cfg["peer_lookback_hours"]) + " 小时的帖子\n"
        + ("\n".join(peer_lines) or "（无）")
        + "\n\n## 她自己最近发过的帖子\n" + ("\n".join(mine_lines) or "（无）")
    )
    body = json.dumps({
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0.4,
        "response_format": {"type": "json_object"},
    }).encode()
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "x-opencode-session": str(uuid.uuid4()),
    }
    try:
        d = get_json(cfg["api_url"], headers=headers, data=body, timeout=180)
    except urllib.error.HTTPError as e:
        sys.exit(f"模型调用失败 {e.code}: {e.read().decode()[:500]}")
    content = d["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.S)
    try:
        return json.loads(m.group(0)).get("picks") or []
    except Exception:  # noqa: BLE001
        print("[warn] 模型输出不是 JSON：", content[:500])
        return []


def open_list_issue(cands, picked):
    """每轮把抓到的新帖全部列进一条 issue，DeepSeek 选中的标 ⭐，由她自己挑。"""
    bj_now = (NOW + timedelta(hours=8)).strftime("%m-%d %H:%M")
    lines = []
    order = sorted(cands, key=lambda c: (c["id"] not in picked, -c["views_per_hour"]))
    for i, c in enumerate(order, 1):
        bj = (datetime.strptime(c["posted_utc"], "%m-%d %H:%M") + timedelta(hours=8)).strftime("%m-%d %H:%M")
        text = re.sub(r"\s+", " ", c["text"]).strip()
        if len(text) > 160:
            text = text[:160] + "…"
        star = "⭐ " if c["id"] in picked else ""
        tag = f"（{picked[c['id']].get('title', '')}）" if c["id"] in picked else ""
        lines.append(
            f"{i}. {star}@{c['account']}{tag} · {bj} · 每小时约 {c['views_per_hour']} 浏览 · {c['likes']} 赞\n"
            f"   {text}\n   {c['url']}"
        )
    title = f"📋 {bj_now} 本轮抓到 {len(cands)} 条"
    body = "⭐ 是 DeepSeek 觉得值得发的，其余按每小时浏览量排序，时间均为北京时间。\n\n" + "\n\n".join(lines)
    _post_issue(title, body)


def _post_issue(title, body):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("RADAR_ASSIGNEE") or (repo or "/").split("/")[0]
    if not token or not repo:
        print("（本地运行，不开 issue）\n", title, "\n", body)
        return
    data = json.dumps({"title": title, "body": body, "assignees": [owner]}).encode()
    r = get_json(f"https://api.github.com/repos/{repo}/issues", data=data, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }, tries=1)
    print("已开 issue:", r.get("html_url"))


def open_issue(pk, c):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("RADAR_ASSIGNEE") or (repo or "/").split("/")[0]
    title = f"🔥 {pk.get('title') or '新选题'}（@{c['account']}）"
    bj = (datetime.strptime(c["posted_utc"], "%m-%d %H:%M") + timedelta(hours=8)).strftime("%m-%d %H:%M")
    body = (
        f"**原帖**：{c['url']}\n\n"
        f"@{c['account']} · 北京时间 {bj} · {c['views']} 浏览 · {c['likes']} 赞 · 每小时约 {c['views_per_hour']} 浏览\n\n"
        f"**为什么报**：{pk.get('why', '')}\n\n"
        f"**短稿**：\n\n{pk.get('draft', '')}\n\n"
        f"---\n原文：\n> " + c["text"].replace("\n", "\n> ")
    )
    if not token or not repo:
        print("（本地运行，不开 issue）\n", title, "\n", body)
        return
    data = json.dumps({"title": title, "body": body, "assignees": [owner]}).encode()
    r = get_json(f"https://api.github.com/repos/{repo}/issues", data=data, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }, tries=1)
    print("已开 issue:", r.get("html_url"))


if __name__ == "__main__":
    main()
