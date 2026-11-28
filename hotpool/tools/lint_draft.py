#!/usr/bin/env python3
"""lint v3: 机械硬拦截 + 引号保护标点空格修复 + 零Token去AI套话 + 中文同行防抄袭(反洗稿撞梗)闸.
用法: python3 lint_draft.py <稿.txt> [--autofix] [--long] [--cn-peers <同行热帖.txt>]
"""
import argparse, os, re, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules

OPEN_BAN = r'^([🚀💡🔥✨📌]|刚看到|刚刷到|刚刚官宣|重大好事|紧急通知|突发情况|炸了炸了|天降福利|羊毛警报|今天的\s*AI\s*圈|今日的\s*AI\s*圈)'
WORD_BAN = [
    '重磅', '炸裂', '颠覆', '太强了', '不得不说', '总而言之', '值得注意的是', '不可否认',
    '赋能', '拭目以待', '欢迎评论区留言', '省流', '我们 AI 圈根本不是这样的', '标志着', '彰显了',
    '科技向善', '冰冷的代码', '有了温度', '存在的意义', '热泪盈眶', '破防了家人们'
]
SLOP_PAT = re.compile(r'(这不仅.{1,16}更是|不是.{1,14}[,，]\s*而是|你们怎么看\s*[?？]?$|大家怎么看\s*[?？]?$)', re.M)
TIME_EXPIRE_BAN = re.compile(r'(刚刚(?!才)|一小时前|半小时前|十分钟前)')
META_BAN = r'(爆出|曝出|网传|疯传|官方数字|浏览量|点赞数|转发数|有博主估|据博主|有人估|据说|听说)'
GROK_LAZY_BAN = re.compile(r'@grok\s*(这是真的|真的吗|真假|解释|总结|怎么看|核实|fact\s*check)', re.I)
POLITICS = ['习近平', '共产党', '台独', '六四', '新疆', '西藏']  # 国内红线, 照旧硬拦
# 用户 2026-11-25 13:58 拍板: 商业/科技新闻里绕不开的外国总统名放行, 但不碰美国党争骂战
FOREIGN_LEADERS = ['特朗普', '川普', '拜登', 'Trump', 'Biden']
PARTISAN = ['共和党', '民主党', 'MAGA', '大选', '选举', '选票', '投票', '弹劾', '左派', '右派', '白左', '红脖子', '独裁']
BANNED_EMOJI = ('😂', '🤡')
# 用户 2026-11-25 14:23: 自己解释笑点 / 论坛搬运工句式 硬拦 (review 总编关同口径)
EXPLAIN_JOKE = re.compile(r'(最狠的是那个|笑点全在|精髓在于|亮点是|标题写的是|最绝的是|最好笑的是|重点是那个)')
FORUM_PORTER = re.compile(
    r'((?:V2EX|v2ex|Reddit|reddit|HN|Hacker\s*News|推特|论坛|知乎|小红书|微博|贴吧|即刻|NGA|虎扑|r/\w+)\s*(?:上|里)?的?\s*有?\s*一位\s*'
    r'(?:网友|老哥|老铁|大哥|兄弟|用户|博主|程序员|开发者|楼主)'
    r'|一位(?:网友|老哥|用户)发帖|发帖标题(?:称|是|写)|网友发帖称)')
EMOJI = re.compile('[\U0001F300-\U0001FAFF\u2600-\u27BF]')
QUOTED = re.compile(r'(「[^」\n]*」|“[^”\n]*”|"[^"\n]*")')


def autofix(t):
    out = []
    for raw_line in t.split('\n'):
        line = re.sub(r'。+\s*$', '', raw_line.rstrip())
        segs = QUOTED.split(line)
        fixed = []
        for idx, s in enumerate(segs):
            if idx % 2 == 1:
                fixed.append(s)
                continue
            s = re.sub(r'(?<![A-Za-z0-9_@/])ChatGPT(?![A-Za-z0-9_])', 'GPT', s)
            s = re.sub(r'(?<![A-Za-z0-9_@/])OpenAI(?![A-Za-z0-9_])', 'OA', s)
            s = s.replace('O/', 'OA')
            s = re.sub(r'(?<![A-Za-z0-9_@/])Anthropic(?![A-Za-z0-9_])', 'A/', s)
            s = s.replace('马斯克', '老马').replace('￥', '¥')
            for a, b in {'，': ', ', '：': ': ', '？': '? ', '；': '; ', '！': '! ', '。': ', '}.items():
                s = s.replace(a, b)
            s = re.sub(r'(?<=[\u4e00-\u9fff])\.\s*(?=[\u4e00-\u9fff])', ', ', s)
            s = re.sub(r' +([,:;?!])', r'\1', s)
            s = re.sub(r'([?!]) +([?!.])', r'\1\2', s)
            s = re.sub(r'([,:;?!]) {2,}', r'\1 ', s)
            s = re.sub(r'([\u4e00-\u9fff])([A-Za-z0-9$@¥])', r'\1 \2', s)
            s = re.sub(r'(?<![\u4e00-\u9fff])(A/)([\u4e00-\u9fff])', r'\1 \2', s)
            s = re.sub(r'([A-Za-z0-9%+])([\u4e00-\u9fff])', r'\1 \2', s)
            fixed.append(s)
        line = ''.join(fixed).rstrip()
        if not line.endswith('...'):
            line = re.sub(r'(?<=[\u4e00-\u9fff])\.$', '', line)
        out.append(line)
    return '\n'.join(out).strip()


def _cn_pure(s):
    return ''.join(re.findall(r'[\u4e00-\u9fff]', QUOTED.sub('', s)))


def check_plagiarism(draft_text, peer_texts, max_contig=14, max_gram_ratio=0.55):
    d_cn = _cn_pure(draft_text)
    if len(d_cn) < max_contig:
        return []
    d_grams = {d_cn[i:i+4] for i in range(len(d_cn) - 3)} if len(d_cn) >= 4 else set()
    fails = []
    for peer in peer_texts:
        p_cn = _cn_pure(peer)
        if len(p_cn) < max_contig:
            continue
        for i in range(len(d_cn) - max_contig + 1):
            sub = d_cn[i:i+max_contig]
            if sub in p_cn:
                fails.append(f'连续撞字(≥{max_contig}字):「{sub}」')
                break
        else:
            if d_grams and len(p_cn) >= 20:
                p_grams = {p_cn[i:i+4] for i in range(len(p_cn) - 3)}
                overlap = len(d_grams & p_grams) / max(len(d_grams), 1)
                if overlap > max_gram_ratio:
                    fails.append(f'句式/用词重合度过高 ({overlap:.0%})')
    return fails


def check(t, rules=None, allow_long=False, peer_texts=None):
    R = rules or hardrules.load()
    MAXC, MAXE = int(R['MAX_CHARS']), int(R['MAX_EMOJI'])
    fails = []
    body = '\n'.join(l for l in t.split('\n') if l.strip())
    first = body.split('\n')[0] if body else ''
    if re.match(OPEN_BAN, first.strip()):
        fails.append(f'开头营销号/禁用开场: {first[:10]}')
    for w in WORD_BAN:
        if w in body:
            fails.append(f'禁用词: {w}')
    unquoted = QUOTED.sub('引文', body)
    sm = SLOP_PAT.search(unquoted)
    if sm:
        fails.append(f'典型 AI 套话句式: {sm.group(1)}')
    tm = TIME_EXPIRE_BAN.search(unquoted)
    if tm:
        fails.append(f'禁用易穿帮短效时间词「{tm.group(1)}」(人工发帖有延迟, 改用今天/刚放出来)')
    if re.search(r'[，：？；！。]', unquoted):
        fails.append('全角标点没改半角 (用 --autofix)')
    if re.search(r'(?<=[\u4e00-\u9fff])\.\s*(?=[\u4e00-\u9fff])', unquoted):
        fails.append('中文句间误用英文句点(.)')
    # 用户 2026-11-25 10:10: 英文词+括号中文注释翻译腔 / 法务免责补丁句 / 括号术语掉书袋
    tq = re.search(r'(?<![A-Za-z])[a-z]{3,}\s*[(（][^)）\n]*[\u4e00-\u9fff][^)）\n]*[)）]', unquoted)
    if tq:
        fails.append(f'翻译腔: 英文词+括号中文注释「{tq.group(0)}」, 直接用口语说')
    dq = re.search(r'(当然[,，]?\s*他(自己)?也?只说|(他|对方|原帖)(自己)?也只是说|严格来说只是|仅代表.{0,6}观点)', unquoted)
    if dq:
        fails.append(f'法务免责补丁句「{dq.group(0)}」, 不确定就写「看统计好像…」')
    pq = re.search(r'[(（][^)）\n]{0,8}(悖论|效应|定律|理论)[)）]', unquoted)
    if pq:
        fails.append(f'括号术语掉书袋「{pq.group(0)}」')
    ej = EXPLAIN_JOKE.search(unquoted)
    if ej:
        fails.append(f'自己解释笑点「{ej.group(1)}」, 包袱让读者自己看出来')
    fp = FORUM_PORTER.search(unquoted)
    if fp:
        fails.append(f'论坛搬运工句式「{fp.group(1)}」, 改成「有个老哥…」或直接写人干了啥')
    if GROK_LAZY_BAN.search(body):
        fails.append('@grok 禁止用于无脑问真假/求解释 (仅允许拟人接梗/当裁判)')
    banned_em = [x.strip() for x in R.get('BANNED_EMOJI', '😂,🤡').split(',') if x.strip()]
    for em in banned_em:
        if em in body:
            fails.append(f'{em} 禁用')
    for idx, ln in enumerate(body.splitlines()):
        uq = QUOTED.sub('引文', ln)
        if re.search(r'!{3,}|\?{4,}', uq) or (idx > 0 and re.search(r'!{2,}|\?{3,}', uq)):
            fails.append('连用 !! 或 ??? 仅首行允许, 正文其余行最多单 ! 和 ??')
            break
    if body.splitlines() and sum(QUOTED.sub('引文', ln).count('!') for ln in body.splitlines()[1:]) > 1:
        fails.append('除首行外感叹号超过 1 个')
    emoji_cap = MAXE * 3 if allow_long else MAXE
    if len(EMOJI.findall(body)) > emoji_cap:
        fails.append(f'表情超过 {emoji_cap} 个')
    if re.search(r'https?://', body):
        fails.append('正文有链接')
    _b = re.sub(r'^\s*有人扒出来?[:：,，]?', '', body, count=1)
    m = re.search(META_BAN, _b)
    if m:
        fails.append(f'正文含禁用转述/刷榜词: {m.group(1)}')
    _trans = [w for w in ('我宣布', '更离谱的是', '最扎心的', '有意思的来了', '所以问题来了', '先看账') if w in body]
    if len(_trans) >= 2:
        fails.append(f'递进词堆叠 (一篇最多 1 个): {"/".join(_trans)}')
    n = len(re.sub(r'\s', '', body))
    if n > MAXC and not allow_long:
        fails.append(f'{n} 字, 超过 {MAXC} (--long 仅限: {R.get("LONG_ONLY", "干货长稿")})')
    for w in POLITICS:
        if w in body:
            fails.append(f'政治敏感: {w}')
    _fl = [w for w in FOREIGN_LEADERS if w in body]
    _pa = [w for w in PARTISAN if w in body]
    if _fl and _pa:
        fails.append(f'美国党争: {"/".join(_fl)} + {"/".join(_pa)} (外国总统名只许出现在商业/科技新闻里)')
    if peer_texts:
        fails.extend(check_plagiarism(body, peer_texts))
    return fails


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('draft')
    ap.add_argument('--autofix', action='store_true')
    ap.add_argument('--long', action='store_true')
    ap.add_argument('--cn-peers', default='')
    ns = ap.parse_args(argv)

    p = Path(ns.draft)
    t = p.read_text(encoding='utf-8')
    f2 = autofix(t)
    if ns.autofix and f2 != t.strip():
        p.write_text(f2 + '\n', encoding='utf-8')
        print('AUTOFIXED')
    target = f2 if ns.autofix else t
    default_peers = hardrules.work_dir() / 'cn_peers_recent.txt'
    peer_file = Path(ns.cn_peers) if ns.cn_peers else default_peers
    peers = [x.strip() for x in peer_file.read_text(encoding='utf-8').split('\n\n') if x.strip()] if peer_file.exists() else []
    fails = check(target, allow_long=ns.long, peer_texts=peers)
    if not ns.autofix and f2 != t.strip():
        fails.append('磁盘原稿尚有未修复的缩写/标点/空格差异, 请先运行 --autofix')
    if fails:
        for f in fails:
            print('FAIL', f)
        return 1
    print('PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
