"""统一路径锚点与 AGENTS.md 硬规则加载器 (全卡 SHA-256 版本绑定)."""
import hashlib, os, re, time
from pathlib import Path


def ws():
    # VEKN_WORKSPACE 优先; HARK_ROOT = 解压包根目录覆盖 (2026-11-25 14:50); 默认 /workspace 不变
    return Path(os.environ.get('VEKN_WORKSPACE') or os.environ.get('HARK_ROOT') or '/workspace')


def agents_path():
    return Path(os.environ.get('HARDRULES_SRC', str(ws() / 'AGENTS.md')))


def playbook_dir():
    return Path(os.environ.get('VEKN_PLAYBOOK', str(ws() / 'x_playbook')))


def work_dir():
    return Path(os.environ.get('VEKN_WORK', str(ws() / 'work')))


def tools_dir():
    return Path(__file__).resolve().parent


def load(src=None):
    p = Path(src) if src else agents_path()
    t = p.read_text(encoding='utf-8')
    m = re.search(r'<!-- HARD -->(.*?)<!-- /HARD -->', t, re.S)
    if not m:
        raise SystemExit(f'{p} 缺【硬规则】区 <!-- HARD --> ... <!-- /HARD -->')
    d = {}
    for l in m.group(1).splitlines():
        mm = re.match(r'\s*-?\s*`?([A-Z_]+)=([^`\s]+)`?', l)
        if mm:
            d[mm.group(1)] = mm.group(2)
    # 哈希整张核心卡: 无论改数值还是改文字归因边界, 均自动触发未交旧凭据重审
    d['_version'] = hashlib.sha256(('vekn-v3\n' + t.strip()).encode('utf-8')).hexdigest()[:12]
    return d


def quiet_now(rules=None, now_ts=None):
    r = rules or load()
    s, e = r['QUIET'].split('-')
    bj = time.gmtime((now_ts if now_ts is not None else time.time()) + 8 * 3600)
    now = bj.tm_hour * 60 + bj.tm_min
    sm = int(s[:2]) * 60 + int(s[3:])
    em = int(e[:2]) * 60 + int(e[3:])
    return (now >= sm or now < em) if sm > em else (sm <= now < em)


# ---- news 防水 (2026-11-25 16:33 用户拍板第四轮): scan12 与 pool_feed 共用同一套判定 ----
_MODEL_FAMILY = r'(?:gpt|chatgpt|claude|gemini|opus|sonnet|haiku|deepseek|qwen|kimi|grok|llama|glm|mistral|sora|veo|niji|midjourney|codex|o)'
CORE_TECH_RE = re.compile(
    rf'(?i)\b{_MODEL_FAMILY}[\s-]*v?\d+(?:\.\d+)*\b'          # 具体模型名 + 版本号: GPT-6.2 / Claude 5 / Qwen4 / o3
    r'|\bv\d+(?:\.\d+)+\b|\b\d+(?:\.\d+)?\s*[bt]\s*(?:params?|参数)?\b(?=.{0,20}(?:model|模型|open|weights|开源))'
    r'|\bpric(?:e|es|ing)\b|\$\s?\d|定价|价格|\bapis?\b'
    r'|open[\s-]?(?:source|weights?)|\bweights\b|开源|权重'
    r'|rate[\s-]*limits?|\bquota\b|限额|额度|限流'
)
_RELEASE_RE = re.compile(r'(?i)\b(?:release[sd]?|launch(?:es|ed|ing)?|ships?|shipped|rolling\s+out|now\s+available)\b|发布|上线|开放')
_MODEL_WORD_RE = re.compile(rf'(?i)\b{_MODEL_FAMILY}\b|\bmodels?\b|模型|neon|astra')
CONTROVERSY_RE = re.compile(
    r'(?i)\b(?:ban|banned|bans|limit|limits|limited|bug|bugs|price|prices|leak|leaked|leaks|outage|outages|down|benchmarks?|open[\s-]?source)\b'
    r'|封号|限流|涨价|降价|泄露|宕机|跑分|开源')
# 大事件词 (2026-11-25 16:52 封版): 全员大会/内部信/离职/裁员/收购/爆料/维权, 与硬词/争议词同档 ×1.5; 不设人名白名单
BIGEVENT_RE = re.compile(
    r'(?i)\b(?:all[\s-]?hands|leaked|memo|resign(?:ed|s|ation)?|layoffs?|lawsuit)\b'
    r'|全员大会|内部信|离职|裁员|收购|爆料|维权')
B2B_NOISE_RE = re.compile(
    r"(?i)partner(?:ship|ing)?\s+with|excited\s+to\s+(?:work|partner)|congrat|we(?:'|’|\s+a)re\s+hiring|join(?:ing)?\s+(?:us|our\s+team)"
    r"|speaking\s+at|see\s+you\s+at|happy\s+(?:holidays|thanksgiving|new\s+year)|thank(?:s|\s+you)\s+to"
    r"|恭喜|祝贺|招聘|诚聘|加入我们|感恩节快乐|新年快乐|节日快乐|合作伙伴|战略合作|荣幸")


def core_tech_signal(text):
    """硬技术信号: 具体模型名/版本号、价格/$、API、开源/权重、限额/额度, 或 发布词 + 模型."""
    t = text or ''
    return bool(CORE_TECH_RE.search(t)) or (bool(_RELEASE_RE.search(t)) and bool(_MODEL_WORD_RE.search(t)))


def hard_word_hit(text):
    """排序层: 命中硬技术信号、争议词或大事件词 (-> ×1.5, 否则 ×1.0)."""
    return core_tech_signal(text) or bool(CONTROVERSY_RE.search(text or '')) or bool(BIGEVENT_RE.search(text or ''))


def news_noise(text):
    """规则层: 纯 B2B 合作客套/祝贺/招聘/节日会议寒暄且不带硬技术信号 -> 返回命中词 (拦); 否则 ''."""
    m = B2B_NOISE_RE.search(text or '')
    if m and not core_tech_signal(text):
        return m.group(0)
    return ''
