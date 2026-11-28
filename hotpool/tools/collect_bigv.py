"""收集中文大V近 7 天爆帖 → /workspace/x_playbook/big_v_samples.md (群聊学习用)
用户 11-14 23:12「多搜集下大v的帖子丢到群里面让他们学习」
入选: 非回复、15-200 字、浏览 ≥ 该号中位 2 倍且 ≥3000; 按浏览排, 留前 40"""
import json, time, urllib.request, statistics, concurrent.futures as cf
ACC = """ohayou792 dotey leo114119 Lihuayu06 HiTw93 fankaishuoai EianLu UFO2002616 heydengai YxzRainy GKev1n
xKaka1456 piazzzzzz laopai1990 Stargridcompass xluchuan xueyu1125 xiangning0 mtrainier2020 Dicklong1999 j4kcdq lingo24
pu3he jimmyhuli wangzhian8848 _FORAB MinLiBuilds Asehunyoyo shx7016 ahuangchat""".split()
BAN = "台湾 大陆居民 政府 共产党 习近平 选举 川普 特朗普".split()
def cjk(t): return sum('\u4e00' <= c <= '\u9fff' for c in t) >= 0.3 * len(t.replace(" ", ""))
def get(a):
    try:
        d = json.load(urllib.request.urlopen(urllib.request.Request(
            f"https://api.fxtwitter.com/2/profile/{a}/statuses?count=40", headers={"User-Agent": "Mozilla/5.0"}), timeout=25))
    except Exception: return a, []
    now = time.time()
    xs = [x for x in d.get("results", []) if now - x.get("created_timestamp", 0) < 7*86400 and not x.get("replying_to")]
    if not xs: return a, []
    med = statistics.median([x.get("views") or 0 for x in xs]) or 1
    return a, [(x.get("views") or 0, round((x.get("views") or 0)/med, 1), a, x["id"], x.get("created_at", "")[:16], x["text"].strip())
               for x in xs if 15 < len(x.get("text") or "") <= 200 and "http" not in x["text"] and cjk(x["text"]) and not any(k in x["text"] for k in BAN)
               and (x.get("views") or 0) >= max(3000, 2*med)]
out, ok = [], []
with cf.ThreadPoolExecutor(10) as ex:
    for a, r in ex.map(get, ACC):
        out += r; ok.append(f"{a}:{len(r)}")
out.sort(reverse=True)
body = "\n\n".join(f"[{v} 浏览, {m}x 该号中位] @{a} {t}\n{tx}" for v, m, a, i, t, tx in out[:40])
open("/workspace/x_playbook/big_v_samples.md", "w").write(
    f"# 中文大V近 7 天爆帖 (更新 {time.strftime('%m-%d %H:%M')}, 只学口气和找点, 不抄句子)\n\n{body}\n")
print(len(out), " ".join(ok))
