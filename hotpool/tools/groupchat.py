#!/usr/bin/env python3
"""群聊写手团 v4 (支持 --mode news|meme · 真异构三刀流 · 原始细节直喂 · 防洗稿撞字 · 零主编磨平):
用法: python3 tools/groupchat.py <facts.txt> [--mode news|meme] [--cn-peers <同行帖.txt>]
"""
import argparse, concurrent.futures as cf, os, re, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules, lint_draft, llm

NEWS_ANGLES = {
    'news_cut': (
        'deepseek-v4.1-flash', 'vekn-gc4-math',
        '【落地算账刀 (angle=news_cut/doc_dig)】别人都在复述参数或表面热闹时, 替普通人算落到头上的账: 比如模型开源算在家跑要多大显存几张卡多久回本、新功能算烧多少额度、涨价算回本线(只用材料中已给参数与硬件/价格基准计算, 没试过严禁写「我试了」), 讲完直接收刀, 禁写「估计/希望」尾巴。 可选技法【第二人称三幕分镜】: 遇到暴涨暴跌、IPO 割韭菜、封号涨价背刺这类题, 不必列 1-2-3, 可用「你」+时间点推进写三段短分镜: 当初你咬牙干了啥 → 同一时刻大厂/大佬悄悄干了啥 → 下一秒结果落下, 用「...」戛然而止, 不解释笑点; 「你」做的事必须是事实表里真实发生的普通人行为, 不编。'
    ),
    'doc_dig': (
        'qwen4-max', '',
        '【翻官话刀 (angle=doc_dig)】抓原文里最体面或最荒诞的一句原话/条款细节, 用大白话「翻译」出潜台词, 笑点只拐一个弯, 用空格和短换行停顿, 严禁套「我靠/一位博主称」。'
    ),
    'versus_vote': (
        'glm-5.4', '',
        '【拉踩互动刀 (angle=versus_vote)】跟竞品已知刀法(封号/挤牙膏/档位限制)做结构对比, 或留一个让读者忍不住站队回嘴的具体抉择(禁写「你们怎么看」水句)。'
    ),
}

MEME_ANGLES = {
    'meme_boss': (
        'deepseek-v4.1-flash', 'vekn-gc4-mb',
        '【订阅党/打工人嘴替吐槽刀 (mode=meme, 纯文即可)】首行前 20 字直接砸出「哪个 AI + 干了啥离谱事」, 不把 AI 名倒装藏到后面; 说人话, 禁「约 N 个贡献者」这类机翻通稿词。只有原新闻本身跟公司/老板/职场有关才拐打工人痛点; 全网猎奇大瓜 (如 GTA 6 泄露版被搬上 PC) 顺着事件本身的梗收刀, 别硬扯「上线前夜/加班演示」班味。严禁编造假官方新闻。 可选技法【第二人称三幕分镜】: 遇到暴涨暴跌、IPO 割韭菜、封号涨价背刺这类题, 不必列 1-2-3, 可用「你」+时间点推进写三段短分镜: 当初你咬牙干了啥 → 同一时刻大厂/大佬悄悄干了啥 → 下一秒结果落下, 用「...」戛然而止, 不解释笑点; 「你」做的事必须是事实表里真实发生的普通人行为, 不编。 可选技法【2 行极简暴论 (30-50 字, 参照 gold #5)】: 把新闻背景砍掉, 只留最狠的一句反差, 讲完即停不解释; 优先套 4 个壳子之一: ① 时间压缩打脸「从『A』到『B』, 只需要 X 天/个月」 ② 钱包翻译「大厂每官宣 X, 我就知道手里旧模型又要 Y」 ③ 高低配荒诞对比「AI 一边能干 X, 一边连我日常 Y 都翻车」 ④ 嘴硬反差「嘴上都在卷 X, 背地里都在卷 Y」; A/B/X/Y 必须来自事实表真实事件, 不编。'
    ),
    'meme_vote': (
        'glm-5.4', '',
        '【毒舌对号入座 + @grok 裁判刀 (mode=meme)】把近期热点槽点做成鲜明的对号入座短句或二选一调侃, 结尾可点名 @grok 当裁判 (禁问真假), 纯文即可; 只有事实表里真有搞笑图片/视频时, 才改写 1-2 句 (≤35 字) 冷补刀, 不解释画面已演出来的动作。严禁虚构涨降价数字。'
    ),
    'meme_punch': (
        'qwen4-max', '',
        '【大模型拟人小剧场刀 (mode=meme)】无图纯文: 把事实表里的真实热点槽点 (扣费争议、模型拉踩、暗改额度、Vibe Coding 翻车) 演成 GPT / Claude / Gemini 等同场景的 2-4 行拟人对话或群聊小剧场, 包袱落在真实槽点上, 一看就是玩笑; 严禁编造假官方公告或假数字。'
    ),
}

STORY_ANGLES = {
    'story_detail': (
        'deepseek-v4.1-flash', 'vekn-gc4-st1',
        '【克制白描刀 (mode=story)】讲清当事人 (写「有个老哥…」或直接写人干了啥并带身份; 禁「V2EX 一位老哥/Reddit 一位网友/网友发帖称」论坛搬运腔, 禁「笑点全在/精髓在于」自己解释笑点) 经历中最戳人心的一个具体动作细节与结果(3-5短行), 像跟朋友平静讲一件真事, 严禁使用「科技向善/冰冷代码有了温度/存在的意义」等煽情鸡汤词!'
    ),
    'story_contrast': (
        'glm-5.4', '',
        '【日常反差共鸣刀 (mode=story)】先摆出大家平时只拿 AI 写周报/算跑分的日常, 再对比这位普通人用 AI 解决真实人生难题的具体一幕, 平实收尾不拔高, 严禁添油加醋编细节。'
    ),
    'story_reversal': (
        'qwen4-max', '',
        '【荒诞反转故事刀 (mode=story, 卡卡置顶 404x 骨架)】一句 8 字内定性钩子起手 (如「年度最惨打工人…」) → 第一幕: 当事人立了什么狠 Flag 或干了什么上头事 → 第二幕: 把仪式感拉满的不可逆动作细节 (交工牌、拍背影照、晒截图、发长文) → 第三幕: 现实光速反转打脸, 点到即止留白; 严禁升华说教, 细节只用事实表里有的, 严禁编造。'
    ),
}



SPECIAL_MOVES = (
    "【灰测自查钩子】新模型灰测/隐藏入口/暗改路由题: 仅当事实表里有已核实的检查步骤 (看哪个版本号/敲什么命令/点哪个菜单) 时, 正文末附 1-2 行极简「怎么看自己中没中」, 勾读者自查后回评论区晒; 事实表没给检查办法绝不编。\n"
    "【跨档掰钱算账刀】新会员档位/限额调整/官宣优惠题: 对照 pricing_truth.md 帮订阅党算「几个 20 刀 Pro 能不能顶一个 200 刀 Ultra/Max」或一份预算怎么搭最划算, 数字只用已核价格。"
)

# 11-25 16:07: 样板按 mode 裁剪 — news 只喂 gold #1-#4, meme 只喂 #5-#6 (AI 段子/猎奇大瓜), story 不喂 gold
# v3.12 (11-26): #1-#3 换成本号真实高流量原帖 (读者处境/跨家拉踩/订阅党避坑), #4 仍是投票清单体 (AGENTS 与 fmt_hint 引用不变)
GOLD_BY_MODE = {'news': (1, 2, 3, 4), 'meme': (5, 6)}


def gold_for_mode(gold_text, mode):
    want = GOLD_BY_MODE.get(mode)
    if not want:
        return ''
    parts = re.split(r'(?m)^(?=## \d+\.)', gold_text)
    keep = [p.strip() for p in parts if (m := re.match(r'## (\d+)\.', p)) and int(m.group(1)) in want]
    return '\n\n'.join(keep)


def _load_precheck():
    """复用 x_playbook/precheck.py 的开头/收尾检查函数 (不复制逻辑)。找不到返回 None。"""
    import importlib.util
    here = Path(__file__).resolve().parent
    for c in (hardrules.playbook_dir() / 'precheck.py', here.parent / 'x_playbook' / 'precheck.py', hardrules.ws() / 'x_playbook' / 'precheck.py'):
        if c.exists():
            try:
                spec = importlib.util.spec_from_file_location('vekn_precheck', str(c))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                continue
    return None


def precheck_filter(candidates):
    """开头前 4 字撞近 3 稿 / 收尾省略号连用的候选提前淘汰; 全被淘汰时原样返回 (不空手)。"""
    pc = _load_precheck()
    if pc is None or not candidates:
        return candidates
    try:
        last3 = pc.recent_bodies()
        kept = [c for c in candidates if not pc.opening_ending_fixes(c[1], last3)]
    except Exception:
        return candidates
    return kept or candidates


def run_groupchat(facts_text, skill_text, mode='news', cn_peer_posts=(), allow_long=False):
    rules = hardrules.load()
    angles = MEME_ANGLES if mode == 'meme' else (STORY_ANGLES if mode == 'story' else NEWS_ANGLES)
    cn_count = len(cn_peer_posts)
    cn_hint = (
        f'注意: 中文圈已有 {cn_count} 条同行热帖, 允许借题换本号切口二创(算账加码/扒源码打脸/跨家拉踩/站队二选一), 严禁平铺复述或连续14字照搬同行原句!'
        if cn_count >= 2 else '当前中文圈少人发, 首行直接甩出最反常的具体点。'
    )
    fmt_hint = (
        '排版与开场铁律: 首行前 20 字必须直亮「哪个 AI/人物 + 干了啥离谱事」; '
        '表情铁律 (用户 2026-11-25 20:29): 严禁 😅 😂 🤡, 需要表情改用 🤣 🤓 😱 🤔 之一; '
        '若素材包含 ≥3 个具体槽点/黑点/选项(如连扒某项目 3 个实锤漏洞), 优先采用 `1 / 2 / 3` 独立成行留白清单体(参照 gold #4), 严禁把多个技术点糊成一整段文字墙! '
        '读者铁律 (用户 2026-11-25 21:22): 写给正在刷 X 的普通人看, 别写自嗨闭环小作文, 尽量把读者拽进局里 (让人好奇想点开、忍不住对号入座, 或留一个让人想在评论区回嘴/站队的口子)。'
        '短帖铁律 (用户 2026-11-25 22:36): 互动/吵架/有配图撑细节的帖, 尽量压到 50–90 字、3 行封顶, 别替读者把正反理由全说完, 把话留给评论区吵。'
        '流量口径 (v3.12 用户 2026-11-26, 依据本号真实流量): news 默认先找读者处境、帮读者算账、实用增量、真实反差, 少复述新闻、少写读者无感的资本/人事消息; '
        '数字可以开头, 但必须是读者有感、带反差的数字 (钱包/额度/自己在用的产品), 别甩无感的市值营收; '
        '字数按题型走, 不强制极简: 极简暴论和短梗 30–60 字; 互动/吵架/配图帖 50–90 字 3 行优先; 硬核瓜/算账/故事按真实信息密度展开, 普通帖 240 字硬上限不变, 真长干货走 --long; '
        '不硬造争议, 不硬塞 @grok, 不替读者解释笑点, 不编亲测经历。'
    )
    _gold_p = hardrules.playbook_dir() / 'gold_samples.md'
    gold_text = gold_for_mode(_gold_p.read_text(encoding='utf-8'), mode) if (_gold_p.exists() and mode != 'story') else ''
    gold_hint = (f"\n=== 本号真帖样板 (只学切口、节奏与收尾; @grok 只在题对得上时用, 严禁抄原梗) ===\n{gold_text}" if gold_text else '')
    gold_hint += f"\n=== 以小博大特种招 (题对得上才用) ===\n{SPECIAL_MOVES}"
    _tp = hardrules.playbook_dir() / 'peer_patterns.md'
    if mode == 'story' and _tp.exists():  # 11-25 16:07: story 只喂同行反转/叙事骨架, 不喂 gold
        gold_hint += f"\n=== 同行爆款骨架 peer_patterns (只学起手/铺垫/收刀结构, 严禁抄原事件词句; 叙事帖表情 0-2 个) ===\n{_tp.read_text(encoding='utf-8')}"
    try:  # 11-25 18:12 用户: 自我迭代, 学用户/Gemini 终版改稿 (edit_lessons.md)
        import learn_edits
        _el = learn_edits.lessons_hint()
    except Exception:
        _el = ''
    if _el:
        gold_hint += f"\n=== 改稿经验 (v3.12: 「用户明确规则」每次照做; 「写法假设」待流量验证, 跟上面真实高流量样板冲突时以样板为准) ===\n{_el}"
    sys_prompt = f"你替中文 X 号 @VeknQAQ 写推文。\n=== 核心规则 ===\n{skill_text}\n{cn_hint}\n{fmt_hint}{gold_hint}"

    def _gen(key):
        model, sess, desc = angles[key]
        ask = (
            f"=== 已核实原始材料与原话 (事实边界严格以此为准) ===\n{facts_text}\n\n"
            f"{desc}\n输出 2 版不同切口短稿, 每版用 ``` 包裹, 不写解释。"
        )
        raw = llm.call(model, [{"role": "system", "content": sys_prompt}, {"role": "user", "content": ask}], sess)
        if not raw and model != 'glm-5.4':
            raw = llm.call('glm-5.4', [{"role": "system", "content": sys_prompt}, {"role": "user", "content": ask}], '')
        blocks = [b.strip() for b in re.findall(r'```(?:\w*\n)?(.*?)```', raw or '', re.S) if b.strip()]
        return key.strip(), blocks

    candidates = []
    with cf.ThreadPoolExecutor(3) as ex:
        for role_key, blocks in ex.map(_gen, angles):
            for b in blocks:
                fixed = lint_draft.autofix(b)
                errs = lint_draft.check(fixed, rules=rules, allow_long=allow_long, peer_texts=cn_peer_posts)
                if not errs:
                    candidates.append((role_key, fixed))

    if not candidates:
        return []
    candidates = precheck_filter(candidates)

    numbered = '\n\n'.join(f'[{i}]\n{txt}' for i, (_, txt) in enumerate(candidates, start=1))
    chk_rule = (
        '当前为段子/搞笑图频模式(meme): 允许假设调侃与身边人吐槽, 但凡编造虚假官方公告/假价格数字、或把原梗意思读反的判驳回。'
        if mode == 'meme' else (
            '当前为高感染力故事模式(story): 必须带单源网友分享归因, 凡添油加醋编造原文没有的催泪细节、或把个人经历写成官方证实的判驳回。'
            if mode == 'story' else
            '当前为新闻模式(news): 凡出现材料没有的数字/时长/本人亲测经历、把单人说法扩成官方或全体的判驳回。'
        )
    )
    chk_prompt = (
        f"你是严格查稿员, 只核事实边界不评文笔。\n原始材料:\n{facts_text}\n\n{chk_rule}\n"
        f"逐版检查 1..{len(candidates)}, 每版严格一行: `[编号] OK` 或 `[编号] 驳回: 原因`。\n\n{numbered}"
    )
    _, chk_res = llm.pick_call(chk_prompt, fast=True)  # 查稿初筛: 轻量思考档 (11-25 14:50); 写稿三刀 _gen 保持原深度
    explicit_ok = {int(m.group(1)) for m in re.finditer(r'^\s*\[?(\d+)\]?\s*OK\b', chk_res or '', re.M)}
    survivors = [candidates[i - 1] for i in sorted(explicit_ok) if 1 <= i <= len(candidates)]
    if not survivors:
        return []

    if len({t for _, t in survivors}) >= 2:  # 正文完全相同的不必 PK; 用户 2026-11-25 21:22: 普通刷推路人 PK 选稿, 只投票不改字, 异常回退原顺序
        try:
            pk_numbered = '\n\n'.join(f'[{i}]\n{txt}' for i, (_, txt) in enumerate(survivors, start=1))
            pk_prompt = (
                "你是刚下班躺床上刷 X 信息流的普通中文用户, 不是 AI 专家也不是编辑。\n"
                "下面几版推文, 按你刷到时的真实反应选最好的两版 (v3.12 用户 2026-11-26 评价口径): "
                "① 哪版最能让你停下来看完? ② 哪版有你不知道的新鲜信息, 或对你自己用 AI 有实际用处? "
                "③ 哪版你最想评论、转发或收藏? ④ 哪版的情绪最自然、最让你有共鸣? "
                "不同稿可以靠不同的东西赢 (有用、好笑、有共鸣、想吵都算), 不要求非得能吵架; "
                "像新闻电报、自说自话、看完直接划走的闭环稿直接淘汰。\n"
                f"只输出一行 `PICK 甲 乙` (两个不同编号, 第一名在前, 范围 1..{len(survivors)}), 不改任何正文, 不写解释。\n\n{pk_numbered}"
            )
            _, pk_res = llm.pick_call(pk_prompt, fast=True)
            m = re.search(r'PICK\s*\[?(\d+)\]?[\s,，]+\[?(\d+)\]?', pk_res or '')
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if a != b and 1 <= a <= len(survivors) and 1 <= b <= len(survivors):
                    return [survivors[a - 1], survivors[b - 1]]
        except Exception:
            pass

    picked, seen_roles = [], set()
    for r_key, txt in survivors:
        if r_key not in seen_roles:
            picked.append((r_key, txt))
            seen_roles.add(r_key)
        if len(picked) == 2:
            break
    if len(picked) < 2:
        for item in survivors:
            if item not in picked:
                picked.append(item)
            if len(picked) == 2:
                break
    return picked


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('facts')
    ap.add_argument('legacy_extra', nargs='*', default=[], help='兼容旧版附加位置参数')
    ap.add_argument('--mode', choices=('news', 'meme', 'story'), default='news')
    ap.add_argument('--long', action='store_true')
    ap.add_argument('--cn-peers', default='')
    ns = ap.parse_args(argv)

    facts_txt = Path(ns.facts).read_text(encoding='utf-8')
    skill_txt = hardrules.agents_path().read_text(encoding='utf-8')
    peer_p = Path(ns.cn_peers) if ns.cn_peers else (hardrules.work_dir() / 'cn_peers_recent.txt')
    peers = [x.strip() for x in peer_p.read_text(encoding='utf-8').split('\n\n') if x.strip()] if peer_p.exists() else []
    top = run_groupchat(facts_txt, skill_txt, mode=ns.mode, cn_peer_posts=peers, allow_long=ns.long)
    if not top:
        print('NO_DRAFTS')
        return 2
    out_file = hardrules.work_dir() / 'groupchat_final.txt'
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(top[0][1] + '\n', encoding='utf-8')
    for idx, (rk, txt) in enumerate(top, start=1):
        print(f'=== 候选{idx} [{rk}] ===\n【定稿】\n{txt}\n【/定稿】\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
