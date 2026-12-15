#!/usr/bin/env python3
"""爆款与一手扫描 v3 (源头/同行分层 + 引用旧闻拦截 + fxtwitter 宕机告警 + 自动导出防撞字同行库):
用法: python3 tools/scan12.py [小时窗口=6]
"""
import concurrent.futures as cf, datetime as dt, json, os, re, sys, urllib.request
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules

CSR_NOISE = re.compile(
    r"(?i)(?:charity|nonprofit|non-profit|philanthrop|mencap|learning\s+disabilit|easy\s+read|sustainability\s+report|climate\s+action)"
)
CORE_TECH_SIGNAL = re.compile(
    r"(?i)(?:\bgpt-\d|\bclaude|\bgemini\s*\d|\bopus|\bsonnet|\bdeepseek|\bqwen|\bkimi|\bsora|\bveo|\bpricing\b|rate[\s-]*limit|\bapis?\b|\bbenchmark|open[- ]?source|\bweights\b)"
)

OFFICIAL = {
    "openai", "openaidevs", "sama", "gdb", "thsottiaux", "anthropicai", "claudeai", "darioamodei",
    "bcherny", "alexalbert__", "googledeepmind", "officiallogank", "demishassabis",
    "deepseek_ai", "_mohansolo", "alibaba_qwen", "kimi_moonshot", "moonshotai", "cursor_ai", "xai",
    # 2026-12-11 对标 LeoChenX 补: 国产厂官号 + Google 官号 + 榜单方
    "zai_org", "minimax_ai", "geminiapp", "sundarpichai", "arena", "artificialanlys", "mustafasuleyman"
}
CN_PEERS = [
    "xKaka1456",
    "xiangning0",
    "heydengai",
    "leo114119",
    "YxzRainy",
    
    "ohayou792",
    "laopai1990",
    "dotey",
    "Lihuayu06",
    "fankaishuoai",
    "EianLu",
    "UFO2002616",
    "GKev1n",
    "op7418",
    "vista8",
    "oran_ge",
    "WaytoAGI",
    "Yuziyyaa",
    # 2026-12-15 对标 feishu: 额度漏洞/检测预警/实操帖做得好
    "feishutoday",
]
# 2026-12-15 对标 feishu: 英文爆款 X 长文 (X Article), 给她做「把文章发给你的 AI」引用帖. 不限 AI 话题, 24 小时内.
ARTICLE_WATCH = [
    "thedankoe", "alexeixbt", "Thefishermanm", "sahilbloom", "thejustinwelsh", "naval",
    "karpathy", "emollick", "swyx", "levelsio",
]
ARTICLE_MIN_VPH = 800


def is_article(s):
    return bool(s.get("article")) or "x.com/i/article/" in (s.get("text") or "")


def article_title(s):
    a = s.get("article") or {}
    if isinstance(a, dict):
        return (a.get("title") or "") + (" | " + a["preview_text"][:100] if a.get("preview_text") else "")
    return ""
EN_WATCH = [
    "OpenAI", "OpenAIDevs", "sama", "gdb", "thsottiaux", "AnthropicAI", "claudeai", "bcherny",
    "alexalbert__", "GoogleDeepMind", "OfficialLoganK", "demishassabis", "deepseek_ai",
    "Alibaba_Qwen", "MoonshotAI", "cursor_ai", "xai", "karpathy", "swyx", "emollick", "simonw",
    "levelsio", "rauchg", "_mohansolo", "RohanPhadte", "testingcatalog", "btibor91", "scaling01", "AndrewCurran",
    # 2026-12-11 对标 LeoChenX 补
    "Kimi_Moonshot", "Zai_org", "MiniMax_AI", "GeminiApp", "sundarpichai", "arena", "ArtificialAnlys", "mustafasuleyman"
]


def filter_post(s, handle, now_utc, max_hrs=6.0, min_vph=3000):
    if not s.get("created_at"):
        return None
    t = dt.datetime.strptime(s["created_at"], "%a %b %d %H:%M:%S %z %Y")
    age_h = (now_utc - t).total_seconds() / 3600.0
    art = is_article(s) and not s.get("replying_to")
    if age_h > (24.0 if art else max_hrs) or age_h < 0:
        return None
    q = s.get("quote") or {}
    if q.get("created_at"):
        qt = dt.datetime.strptime(q["created_at"], "%a %b %d %H:%M:%S %z %Y")
        if (now_utc - qt).total_seconds() / 3600.0 > 24.0:
            return None
    txt = (s.get("text") or "").replace("\n", " ")
    if art:
        txt = (article_title(s) + " " + txt).strip()
    qtxt = (q.get("text") or "").replace("\n", " ")
    full_txt = f"{txt} {qtxt}".strip()
    if CSR_NOISE.search(full_txt) and not CORE_TECH_SIGNAL.search(full_txt):
        return None
    if hardrules.news_noise(full_txt):  # 16:33 第四轮: B2B 合作客套/祝贺/招聘/寒暄 (与 pool_feed 入池同一函数)
        return None
    views = int(s.get("views") or 0)
    vph = views / max(age_h, 0.25)
    if art:
        if vph < ARTICLE_MIN_VPH:
            return None
        return (vph, views, age_h, "[英文长文]", handle, str(s.get("id", "")), txt[:180], "")
    is_official = handle.lower() in OFFICIAL and not s.get("replying_to")
    is_cn_peer = handle in CN_PEERS
    eff_min_vph = min(min_vph, 1500) if is_cn_peer else min_vph
    if not (is_official and age_h <= 0.75) and vph < eff_min_vph:
        return None
    tag = "[一手官宣]" if is_official else ("[中文同行]" if is_cn_peer else "[外网风向]")
    return (vph, views, age_h, tag, handle, str(s.get("id", "")), txt[:180], qtxt[:120])


def format_report(hits):
    lines = ["=== 一手源头与外网高热 (只从此处或官方文档取事实) ==="]
    for r in [x for x in hits if x[3] != "[中文同行]"][:25]:
        lines.append(f"{r[0]:>8.0f}/h {r[1]:>8} {r[2]:4.1f}h {r[3]} @{r[4]} https://x.com/{r[4]}/status/{r[5]} | {r[6]}" + (f" || Q:{r[7]}" if r[7] else ""))
    lines.append("\n=== 中文同行高热爆款 (可借题拆骨换刀二创, 涉及硬事实/数字先回溯核源, 禁整句照抄!) ===")
    for r in [x for x in hits if x[3] == "[中文同行]"][:20]:
        lines.append(f"{r[0]:>8.0f}/h {r[1]:>8} {r[2]:4.1f}h {r[3]} @{r[4]} https://x.com/{r[4]}/status/{r[5]} | {r[6]}" + (f" || Q:{r[7]}" if r[7] else ""))
    return "\n".join(lines)


def main():
    hrs = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    now = dt.datetime.now(dt.timezone.utc)
    all_acc = list(dict.fromkeys(EN_WATCH + CN_PEERS + ARTICLE_WATCH))

    def _grab(h):
        try:
            req = urllib.request.Request(f"https://api.fxtwitter.com/2/profile/{h}/statuses?count=20",
                                         headers={"User-Agent": "hark-agent/1.0"})
            res = json.load(urllib.request.urlopen(req, timeout=20)).get("results", [])
            return h, res, True
        except Exception:
            return h, [], False

    hits, cn_texts, ok_cnt = [], [], 0
    with cf.ThreadPoolExecutor(16) as ex:
        for h, posts, ok in ex.map(_grab, all_acc):
            if ok:
                ok_cnt += 1
            for s in posts:
                if h in CN_PEERS and not s.get("replying_to") and s.get("text"):
                    try:
                        t = dt.datetime.strptime(s["created_at"], "%a %b %d %H:%M:%S %z %Y")
                        if (now - t).total_seconds() <= 12 * 3600:
                            cn_texts.append(s["text"].strip())
                    except Exception:
                        pass
                try:
                    item = filter_post(s, h, now, max_hrs=hrs)
                    if item:
                        hits.append(item)
                except Exception:
                    pass

    if ok_cnt < len(all_acc) * 0.35:
        print(f"SOURCE_ERR fxtwitter 大面积请求失败 ({ok_cnt}/{len(all_acc)} 成功), 请勿误判为无热点!")
        return 2

    wk = hardrules.work_dir()
    wk.mkdir(parents=True, exist_ok=True)
    (wk / 'cn_peers_recent.txt').write_text('\n\n'.join(cn_texts[:40]), encoding='utf-8')
    hits.sort(reverse=True)
    print(format_report(hits))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
