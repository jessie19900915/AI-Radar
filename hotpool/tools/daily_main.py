#!/usr/bin/env python3
"""当日主线大热点 (用户 2026-11-27 23:15 定):
- 自动主线: 中文同行 3 小时内 >=3 个账号在吵同一事件, 每天最多 1 个;
- 用户点名主线: 用户在聊天里点名, 每天可再加 1 个;
- 单个主线每天默认上限 6 条 (用户点名追加才放宽), 非主线仍按 MAX_BIG_EVENT_ANGLES;
- 状态写 state/daily_main.json, 跨日自动清零 (读时判日期, housekeep 也会清).
用法:
  python3 tools/daily_main.py show
  python3 tools/daily_main.py set-auto <event> --peers a,b,c [--url U ...]
  python3 tools/daily_main.py set-user <event> [--cap N]
  python3 tools/daily_main.py raise-cap <event> <N>      # 仅用户点名追加时用
"""
import argparse, json, os, sys, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hardrules
from fs_util import atomic_write_text, file_lock

DEFAULT_CAP = 6
MIN_AUTO_PEERS = 3


def _today(now_ts=None):
    return time.strftime('%Y-%m-%d', time.gmtime((now_ts if now_ts is not None else time.time()) + 8 * 3600))


def _path(pb=None):
    return (Path(pb) if pb else hardrules.playbook_dir()) / 'state' / 'daily_main.json'


def load(pb=None, now_ts=None):
    p = _path(pb)
    empty = {'date': _today(now_ts), 'mains': []}
    if not p.exists():
        return empty
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return empty
    return d if d.get('date') == _today(now_ts) else empty


def _save(d, pb=None):
    p = _path(pb)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(d, ensure_ascii=False, indent=1))


def find(event, pb=None, now_ts=None):
    ev = (event or '').lower()
    for m in load(pb, now_ts)['mains']:
        if m['event'].lower() == ev:
            return m
    return None


def set_main(event, kind, peers=(), urls=(), cap=None, pb=None, now_ts=None):
    p = _path(pb)
    p.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(p.with_suffix('.lock')):
        d = load(pb, now_ts)
        if any(m['event'].lower() == event.lower() for m in d['mains']):
            return 1, f'已是今日主线: {event}'
        if kind == 'auto':
            peers = sorted({x.strip().lstrip('@') for x in peers if x.strip()})
            if len(peers) < MIN_AUTO_PEERS:
                return 1, f'自动主线需 3 小时内 >={MIN_AUTO_PEERS} 个中文同行账号, 现只有 {len(peers)} 个'
            if any(m['kind'] == 'auto' for m in d['mains']):
                return 1, '今天已有 1 个自动主线, 不能再自动升级'
        elif kind == 'user':
            if any(m['kind'] == 'user' for m in d['mains']):
                return 1, '今天已有 1 个用户点名主线'
        else:
            return 1, f'未知 kind: {kind}'
        d['mains'].append({'event': event, 'kind': kind, 'peers': list(peers), 'urls': list(urls),
                           'cap': int(cap) if cap else DEFAULT_CAP,
                           'set_at': time.strftime('%H:%M', time.gmtime((now_ts or time.time()) + 8 * 3600))})
        _save(d, pb)
        return 0, f'OK 今日主线 [{kind}] {event} 上限 {cap or DEFAULT_CAP} 条'


def raise_cap(event, cap, pb=None, now_ts=None):
    p = _path(pb)
    with file_lock(p.with_suffix('.lock')):
        d = load(pb, now_ts)
        for m in d['mains']:
            if m['event'].lower() == event.lower():
                m['cap'] = int(cap)
                _save(d, pb)
                return 0, f'OK {event} 上限改为 {cap} (用户点名追加)'
        return 1, f'{event} 不是今日主线'


def clear_stale(pb=None, now_ts=None):
    p = _path(pb)
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        d = {}
    if d.get('date') != _today(now_ts):
        p.unlink(missing_ok=True)
        return True
    return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show')
    a = sub.add_parser('set-auto'); a.add_argument('event'); a.add_argument('--peers', required=True); a.add_argument('--url', action='append', default=[])
    u = sub.add_parser('set-user'); u.add_argument('event'); u.add_argument('--cap', type=int, default=None)
    r = sub.add_parser('raise-cap'); r.add_argument('event'); r.add_argument('cap', type=int)
    ns = ap.parse_args(argv)
    if ns.cmd == 'show':
        print(json.dumps(load(), ensure_ascii=False, indent=1)); return 0
    if ns.cmd == 'set-auto':
        rc, msg = set_main(ns.event, 'auto', peers=ns.peers.split(','), urls=ns.url)
    elif ns.cmd == 'set-user':
        rc, msg = set_main(ns.event, 'user', cap=ns.cap)
    else:
        rc, msg = raise_cap(ns.event, ns.cap)
    print(msg if rc == 0 else f'FAIL {msg}')
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
