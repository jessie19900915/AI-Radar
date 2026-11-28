#!/usr/bin/env python3
"""同题反共识多角度拆解器 (解决「大家都在发同一条新闻, 我切哪个角度热度最高且不撞车」):
用法: python3 tools/angles.py <facts.txt> [--cn-peers <同行热帖.txt>]
输出:
  1. 盘点中文同行已经发烂的正面角度 (标红避开);
  2. 生成 4 个互不重叠的破圈落地切口(如本地部署几张卡几年回本 / 跑通一次烧几刀额度 / 竞品谁最难受 / 衍生段子), 推荐热度潜力最高的 1-2 个!
"""
import argparse, os, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules, llm
from groupchat import SPECIAL_MOVES


def brainstorm_angles(facts_text, cn_peers=(), pricing_text=''):
    peer_block = '\n---\n'.join(cn_peers[:15]) if cn_peers else '(暂无中文同行发过, 处于首发蓝海期)'
    _pp = hardrules.playbook_dir() / 'peer_patterns.md'
    peer_patterns = _pp.read_text(encoding='utf-8') if _pp.exists() else ''
    prompt = (
        f"=== 同行爆款骨架 (可借结构, 禁抄词句) ===\n{peer_patterns}\n\n"
        f"=== 以小博大特种招 (题对得上就在对应角度里用上; 灰测自查只用事实表里已核的检查步骤) ===\n{SPECIAL_MOVES}\n\n"
        f"你是 @VeknQAQ 的爆款策划。下面是刚抓到的热点事实 (可能来自一手官宣、外网热帖或中文同行高热爆款):\n{facts_text}\n\n"
        f"=== 常驻套餐与硬件算账基准 ===\n{pricing_text}\n\n"
        f"=== 中文同行近 12h 热帖 (分析爆点痛点并避开照抄) ===\n{peer_block}\n\n"
        f"任务: 先拆透原帖爆在哪个痛点/反差, 再给出差异化二创切口 (禁平铺复述表面参数或照搬同行句子), 严格按 6 段输出:\n"
        f"【原帖爆点拆解】: 一句话点破中文同行爆款或外网热帖爆在哪个核心痛点/反差\n"
        f"【已被同行发烂的角度】: 一句话指出大家都在复述什么 (写稿必须避开, 禁整句照抄)\n"
        f"【角度1·算账加码 (doc_dig)】: 把抽象参数/规则/槽点折算成普通人落到头上的钱、硬件张数、回本年数或单次额度消耗 (若有参数请给出 calc_cost.py 参数建议)\n"
        f"【角度2·扒源码/PR回旋镖打脸 (user_pitfall)】: 深挖一手源码、GitHub PR/Issue、文档小字或历史承诺打脸点 (若有 ≥3 个实锤槽点建议用 1/2/3 留白清单体)\n"
        f"【角度3·跨家拉踩 / 站队二选一 (versus_vote)】: 这事出来哪家竞品、哪类中间商(如套壳站/闲鱼号商)或哪档老订户最难受, 或抛出让评论区忍不住站队回嘴的具体二选一抉择\n"
        f"【角度4·冷幽默段子 (meme_roast)】: 顺着最荒诞的一个点拐到程序员/打工人日常或事件本身梗的一句话神吐槽。\n"
        f"最后一行写 `【最推荐首打角度】: 角度X — 一句话理由`。"
    )
    _, out = llm.pick_call(prompt)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('facts')
    ap.add_argument('--cn-peers', default='')
    ns = ap.parse_args(argv)

    facts_txt = Path(ns.facts).read_text(encoding='utf-8')
    pb = hardrules.playbook_dir()
    pricing_txt = (pb / 'pricing_truth.md').read_text(encoding='utf-8') if (pb / 'pricing_truth.md').exists() else ''
    peer_p = Path(ns.cn_peers) if ns.cn_peers else (hardrules.work_dir() / 'cn_peers_recent.txt')
    peers = [x.strip() for x in peer_p.read_text(encoding='utf-8').split('\n\n') if x.strip()] if peer_p.exists() else []
    res = brainstorm_angles(facts_txt, peers, pricing_txt)
    if not res:
        print('ERR 模型未返回角度拆解')
        return 1
    print(res)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
