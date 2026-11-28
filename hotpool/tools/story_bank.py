#!/usr/bin/env python3
"""常青故事库 (用户 2026-11-25 17:31).

库: /workspace/x_playbook/story_bank.jsonl, 每行 {id,type,title,url,quote,used,...}
  id = sha1(url 规范化)[:12], type ∈ reversal/warm/funny; 不带 --type 时 pop 优先出 reversal.

用法:
  story_bank.py pop [--type reversal|warm|funny]   打印 1 条 used=false (不标记), 无则 BANK_EMPTY
  story_bank.py mark <id>                 交稿后标 used=true
  story_bank.py add <jsonl文件>           合并新条目 (按 id 去重, 必须有 http url 与 quote)
  story_bank.py list                      标题清单
"""
import hashlib, json, os, random, sys, tempfile

BANK = os.path.join(os.environ.get('HARK_ROOT', '/workspace'), 'x_playbook', 'story_bank.jsonl')
TYPES = ('reversal', 'warm', 'funny')  # reversal 优先 (用户 2026-11-25 17:49)


def norm_url(u):
    u = (u or '').strip()
    for p in ('https://', 'http://'):
        if u.startswith(p):
            u = u[len(p):]
    if u.startswith('www.'):
        u = u[4:]
    u = u.replace('twitter.com/', 'x.com/')
    return u.split('#')[0].rstrip('/').lower()


def make_id(url):
    return hashlib.sha1(norm_url(url).encode('utf-8')).hexdigest()[:12]


def load(path=None):
    path = path or BANK
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def save(rows, path=None):
    path = path or BANK
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix='.tmp')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    os.replace(tmp, path)


def add(rows_in, path=None):
    rows = load(path)
    seen = {r['id'] for r in rows}
    added, skipped = 0, []
    for r in rows_in:
        url = (r.get('url') or '').strip()
        if r.get('type') not in TYPES or not url.startswith('http') or not (r.get('quote') or '').strip() or not (r.get('title') or '').strip():
            skipped.append((r.get('title'), 'missing field'))
            continue
        rid = make_id(url)
        if rid in seen:
            skipped.append((r.get('title'), 'dup'))
            continue
        row = {'id': rid, 'type': r['type'], 'title': r['title'].strip(), 'url': url,
               'quote': r['quote'].strip(), 'used': False}
        for k in ('source', 'date'):
            if r.get(k):
                row[k] = r[k]
        rows.append(row)
        seen.add(rid)
        added += 1
    save(rows, path)
    return added, skipped


def pop(kind=None, path=None):
    pool = [r for r in load(path) if not r.get('used') and (kind is None or r.get('type') == kind)]
    if kind is None:
        rev = [r for r in pool if r.get('type') == 'reversal']
        pool = rev or pool
    return random.choice(pool) if pool else None


def mark(rid, path=None):
    rows = load(path)
    hit = False
    for r in rows:
        if r['id'] == rid:
            r['used'] = True
            hit = True
    if hit:
        save(rows, path)
    return hit


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == 'pop':
        kind = argv[argv.index('--type') + 1] if '--type' in argv else None
        r = pop(kind)
        if not r:
            print('BANK_EMPTY')
            return 0
        print(json.dumps(r, ensure_ascii=False))
        print(f'# 交稿后跑: python3 /workspace/tools/story_bank.py mark {r["id"]}')
        return 0
    if cmd == 'mark':
        ok = mark(argv[1])
        print('OK' if ok else 'NOT_FOUND')
        return 0 if ok else 1
    if cmd == 'add':
        a, s = add(load(argv[1]))
        print(f'added={a} skipped={len(s)}')
        for t, why in s:
            print(f'  skip: {t} ({why})')
        return 0
    if cmd == 'list':
        for r in load():
            print(f"{r['type']}\t{'USED' if r.get('used') else '-'}\t{r['id']}\t{r['title']}\t{r.get('source','')}")
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
