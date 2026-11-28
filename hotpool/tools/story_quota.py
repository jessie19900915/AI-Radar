#!/usr/bin/env python3
"""每日爆点故事保底席位 (用户 2026-11-25 17:49).

数 ledger_1114.md 里今天 (Asia/Shanghai) 已交的 story_touch (作废的不算):
  已过 11:00 且今天 0 条, 或已过 17:00 且今天不足 2 条 -> 打印 STORY_FIRST
  否则 -> 打印 NORMAL
第二行打印 story_touch_today=<n>.
"""
import os, sys, datetime
from zoneinfo import ZoneInfo

LEDGER = os.path.join(os.environ.get('HARK_ROOT', '/workspace'), 'x_playbook', 'ledger_1114.md')


def count_today(now, path=LEDGER):
    day = now.strftime('%Y-%m-%d')
    ready, voided = [], set()
    if not os.path.exists(path):
        return 0
    for line in open(path, encoding='utf-8'):
        if not line.startswith(day):
            continue
        cols = [c.strip() for c in line.split('|')]
        if len(cols) < 6:
            continue
        if '作废' in line:
            voided.add(cols[5])
        elif cols[1] == 'DRAFT_READY' and cols[2] == 'story_touch':
            ready.append(cols[5])
    return sum(1 for f in ready if f not in voided)


def decide(now, n):
    hm = now.hour * 60 + now.minute
    if (hm >= 11 * 60 and n == 0) or (hm >= 17 * 60 and n < 2):
        return 'STORY_FIRST'
    return 'NORMAL'


def main():
    now = datetime.datetime.now(ZoneInfo('Asia/Shanghai'))
    n = count_today(now)
    print(decide(now, n))
    print(f'story_touch_today={n}')


if __name__ == '__main__':
    main()
