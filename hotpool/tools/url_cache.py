"""本地 URL 短时缓存 (2026-11-25 14:18 提速): review / pool_feed / vision_facts 共用同一目录.
只缓存成功的非空结果, 默认 30 分钟有效; 目录 = hardrules.work_dir()/url_cache/<sha1>.json."""
import hashlib, json, random, time
import hardrules
from fs_util import atomic_write_text

TTL = 1800


def cache_dir():
    return hardrules.work_dir() / 'url_cache'


def _path(key):
    return cache_dir() / f"{hashlib.sha1(key.encode('utf-8')).hexdigest()}.json"


def get(key, ttl=TTL):
    p = _path(key)
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
        if d.get('key') == key and time.time() - float(d.get('ts', 0)) <= ttl and d.get('body'):
            return d['body']
    except (OSError, ValueError, TypeError):
        pass
    return None


def put(key, body):
    if not body:
        return
    try:
        atomic_write_text(_path(key), json.dumps({'key': key, 'ts': time.time(), 'body': body}, ensure_ascii=False))
        if random.random() < 0.02:
            prune()
    except OSError:
        pass


def prune(max_age=4 * TTL):
    now = time.time()
    for p in cache_dir().glob('*.json'):
        try:
            if now - p.stat().st_mtime > max_age:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def cached(key, fn, ttl=TTL):
    hit = get(key, ttl)
    if hit is not None:
        return hit
    body = fn()
    put(key, body)
    return body
