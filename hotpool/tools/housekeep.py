#!/usr/bin/env python3
"""长跑定容看门狗 v3 (每晚 23:40 收口自动执行, 锁死单轮上下文与磁盘体积 O(1) 不膨胀):
1. ledger_1114.md 活跃区只保留最新 50 行, 超出归档至 archive/ledger_YYYYMM.md;
2. deliveries.jsonl 活跃区只留近 14 天记录 + 全部未决 pending, 旧记录归档至 archive/deliveries_YYYYMM.jsonl;
3. review_log.md / review_fail.txt 截断保留末 500 行; bigv_seen.txt / meme_seen.txt 保留末 2000 条;
4. 清理 /workspace/work/ 下超过 72 小时的临时草稿与日志;
5. (2026-11-25 14:50) forum_topics_seen.txt 保留末 2000 行; work/url_cache/ 下超 24h 的缓存文件清掉.
6. (2026-11-26 v3.12) 清理前先跑 post_track.snapshot() 保存交付稿正文 (state/draft_texts.jsonl).
7. (2026-11-27) 跨日清掉 state/daily_main.json (当日主线).
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hardrules
from fs_util import atomic_write_jsonl, atomic_write_text, file_lock

SEEN_KEEP = 2000                  # *_seen.txt (含 forum_topics_seen.txt) 保留最近 N 行
URL_CACHE_MAX_AGE_S = 24 * 3600   # work/url_cache 超 24h 清理 (缓存本身 30 分钟过期)


def run_housekeep(playbook_dir=None, work_dir=None, now_ts=None):
    pb = Path(playbook_dir) if playbook_dir else hardrules.playbook_dir()
    wk = Path(work_dir) if work_dir else hardrules.work_dir()
    now = now_ts if now_ts is not None else time.time()
    ym = time.strftime('%Y%m', time.gmtime(now + 8 * 3600))
    arch = pb / 'archive'
    arch.mkdir(parents=True, exist_ok=True)
    st = pb / 'state'
    st.mkdir(parents=True, exist_ok=True)
    stats = {'ledger_archived': 0, 'deliveries_archived': 0, 'work_deleted': 0, 'seen_trimmed': 0, 'url_cache_deleted': 0}

    # v3.12 (2026-11-26): 删 work/ 草稿、归档交付表之前, 先把 delivered/void 稿正文存进 state/draft_texts.jsonl, 供发帖追踪复盘
    try:
        import post_track
        stats['drafts_snapshot'] = post_track.snapshot(pb)
    except Exception as e:
        stats['drafts_snapshot'] = f'ERR {e!r}'[:160]

    with file_lock(st / 'deliveries.lock'):
        ledger = pb / 'ledger_1114.md'
        if ledger.exists():
            lines = [l for l in ledger.read_text(encoding='utf-8').splitlines() if l.strip()]
            if len(lines) > 50:
                old, keep = lines[:-50], lines[-50:]
                with (arch / f'ledger_{ym}.md').open('a', encoding='utf-8') as f:
                    f.write('\n'.join(old) + '\n')
                atomic_write_text(ledger, '\n'.join(keep) + '\n')
                stats['ledger_archived'] = len(old)

        dl = st / 'deliveries.jsonl'
        if dl.exists():
            rows = [json.loads(l) for l in dl.read_text(encoding='utf-8').splitlines() if l.strip()]
            keep_r, old_r = [], []
            for r in rows:
                age = now - float(r.get('ts', now))
                if r.get('status') == 'pending' or age <= 14 * 86400:
                    keep_r.append(r)
                else:
                    old_r.append(r)
            if old_r:
                with (arch / f'deliveries_{ym}.jsonl').open('a', encoding='utf-8') as f:
                    for r in old_r:
                        f.write(json.dumps(r, ensure_ascii=False) + '\n')
                atomic_write_jsonl(dl, keep_r)
                stats['deliveries_archived'] = len(old_r)

        for fname in ('review_log.md', 'review_fail.txt'):
            fp = pb / fname
            if fp.exists():
                ls = fp.read_text(encoding='utf-8').splitlines()
                if len(ls) > 500:
                    atomic_write_text(fp, '\n'.join(ls[-500:]) + '\n')

        for sname in ('bigv_seen.txt', 'meme_seen.txt', 'status_incidents_seen.txt', 'forum_topics_seen.txt'):
            sp = st / sname
            if sp.exists():
                ids = sp.read_text(encoding='utf-8').splitlines()
                if len(ids) > SEEN_KEEP:
                    atomic_write_text(sp, '\n'.join(ids[-SEEN_KEEP:]) + '\n')
                    stats['seen_trimmed'] += len(ids) - SEEN_KEEP

    if wk.exists():
        for p in wk.iterdir():
            if p.is_file() and p.name != 'cn_peers_recent.txt':
                if now - p.stat().st_mtime > 72 * 3600:
                    p.unlink(missing_ok=True)
                    stats['work_deleted'] += 1
    uc = wk / 'url_cache'
    if uc.is_dir():
        for p in uc.iterdir():
            if p.is_file() and now - p.stat().st_mtime > URL_CACHE_MAX_AGE_S:
                p.unlink(missing_ok=True)
                stats['url_cache_deleted'] += 1
    # 2026-11-27 23:15 用户: 当日主线 state/daily_main.json 跨日自动清零
    try:
        import daily_main
        stats['daily_main_cleared'] = daily_main.clear_stale(pb, now)
    except Exception as e:
        stats['daily_main_cleared'] = f'ERR {e!r}'[:120]
    return stats


if __name__ == '__main__':
    print(json.dumps(run_housekeep(), ensure_ascii=False))
