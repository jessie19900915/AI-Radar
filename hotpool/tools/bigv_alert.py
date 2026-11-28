#!/usr/bin/env python3
"""外网大 V 突发雷达 v3 (一手官号免门槛 + 过滤纯回帖与非AI图 + 仅在下游确认落盘后才写 seen 防吞帖):
用法:
  python3 tools/bigv_alert.py [最大帖龄分钟=60]
  python3 tools/bigv_alert.py --mark-seen <tweet_id>
"""
import concurrent.futures as cf, datetime as dt, json, os, re, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules
from fs_util import file_lock

ACC = """sama OpenAI OpenAIDevs ChatGPTapp thsottiaux gdb markchen90
AnthropicAI claudeai DarioAmodei alexalbert__ bcherny
GoogleDeepMind GoogleAI demishassabis OfficialLoganK sundarpichai JeffDean GeminiApp
elonmusk xai grok nvidia
deepseek_ai Alibaba_Qwen MoonshotAI Kimi_Moonshot
karpathy ylecun emollick swyx simonw levelsio rauchg
testingcatalog btibor91 scaling01 AndrewCurran cursor_ai OpenRouterAI lmarena_ai""".split()

OFFICIAL_FAST = {
    "openai", "openaidevs", "chatgptapp", "sama", "gdb", "thsottiaux",
    "anthropicai", "claudeai", "darioamodei", "bcherny",
    "googledeepmind", "googleai", "officiallogank", "geminiapp",
    "deepseek_ai", "alibaba_qwen", "moonshotai", "xai"
}
KW = re.compile(
    r"(?i)\b(ai|agi|gpt|openai|chatgpt|codex|claude|anthropic|opus|sonnet|haiku|gemini|deepmind|grok|xai|llm|model|models|nvidia|gpu|deepseek|qwen|kimi|agent|agents|benchmark|cursor|sora|veo|o\d)\b"
)
CSR_NOISE = re.compile(
    r"(?i)(?:charity|nonprofit|non-profit|philanthrop|mencap|learning\s+disabilit|easy\s+read|sustainability\s+report|climate\s+action)"
)
CORE_TECH_SIGNAL = re.compile(
    r"(?i)(?:\bgpt-\d|\bclaude|\bgemini\s*\d|\bopus|\bsonnet|\bdeepseek|\bqwen|\bkimi|\bsora|\bveo|\bpricing\b|rate[\s-]*limit|\bapis?\b|\bbenchmark|open[- ]?source|\bweights\b)"
)


def state_path():
    return hardrules.playbook_dir() / 'state' / 'bigv_seen.txt'


def mark_seen(tid):
    sp = state_path()
    with file_lock(sp.with_suffix('.lock')):
        old = sp.read_text(encoding='utf-8').split() if sp.exists() else []
        if str(tid) not in old:
            old.append(str(tid))
        sp.write_text('\n'.join(old[-2000:]) + '\n', encoding='utf-8')


def eval_candidate(s, handle, now_utc, max_min=60.0):
    if not s.get("created_at"):
        return None
    t = dt.datetime.strptime(s["created_at"], "%a %b %d %H:%M:%S %z %Y")
    m = (now_utc - t).total_seconds() / 60.0
    if m > max_min or m < 0:
        return None
    if (s.get("author") or {}).get("screen_name", "").lower() != handle.lower():
        return None
    # 过滤无引用的普通日常回帖
    if s.get("replying_to") and not s.get("quote"):
        return None
    q = s.get("quote") or {}
    if q.get("created_at"):
        qt = dt.datetime.strptime(q["created_at"], "%a %b %d %H:%M:%S %z %Y")
        if (now_utc - qt).total_seconds() > 24 * 3600:
            return None
    txt = ((s.get("text") or "") + " " + (q.get("text") or "")).strip()
    if CSR_NOISE.search(txt) and not CORE_TECH_SIGNAL.search(txt):
        return None
    is_off = handle.lower() in OFFICIAL_FAST
    ai = bool(KW.search(txt)) or (is_off and handle.lower() not in {"elonmusk", "nvidia"})
    if not ai:
        return None
    views = int(s.get("views") or 0)
    fol = int((s.get("author") or {}).get("followers") or 0)
    vph = views / max(m / 60.0, 0.2)
    # 官号 30 分钟内一手主帖免热度门槛; 其余执行起速门槛
    hot = (is_off and m <= 30) or vph >= 30000 or (fol and views >= 0.03 * fol and m <= 60)
    if not hot:
        return None
    url = s.get("url") or f"https://x.com/{handle}/status/{s['id']}"
    return (vph, views, m, handle, fol, str(s["id"]), url, txt[:220].replace("\n", " "))


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    if len(args) >= 2 and args[0] == '--mark-seen':
        mark_seen(args[1])
        print(f'OK seen {args[1]}')
        return 0

    max_min = float(args[0]) if args else 60.0
    sp = state_path()
    seen = set(sp.read_text(encoding='utf-8').split()) if sp.exists() else set()
    now = dt.datetime.now(dt.timezone.utc)

    def _grab(h):
        for _ in range(2):
            try:
                req = urllib.request.Request(f"https://api.fxtwitter.com/2/profile/{h}/statuses?count=15",
                                             headers={"User-Agent": "hark-agent/1.0"})
                return h, json.load(urllib.request.urlopen(req, timeout=20)).get("results", []), True
            except Exception:
                time.sleep(1)
        return h, [], False

    cand, ok_cnt = [], 0
    with cf.ThreadPoolExecutor(16) as ex:
        for h, rows, ok in ex.map(_grab, ACC):
            if ok:
                ok_cnt += 1
            for s in rows:
                try:
                    c = eval_candidate(s, h, now, max_min)
                    if c and c[5] not in seen:
                        cand.append(c)
                except Exception:
                    pass

    if ok_cnt < len(ACC) * 0.35:
        print(f"SOURCE_ERR fxtwitter 异常 ({ok_cnt}/{len(ACC)})")
        return 2
    cand.sort(reverse=True)
    if not cand:
        print("NO_ALERT")
        return 0
    # 注意: 此处只打印前 5 条供下游拉取核实, 绝不提前把整批写入 seen!
    for r in cand[:5]:
        print(f"{r[0]:>8.0f}/h {r[1]:>8} {r[2]:3.0f}min @{r[3]} ({r[4]} 粉) {r[6]} | {r[7]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
