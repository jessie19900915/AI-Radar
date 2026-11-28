#!/usr/bin/env python3
"""DeepSeek 官方搜索 v3 (--days 时效过滤; 无日期只保留一手社区/官方域名, 百家号/CSDN/smzdm 等无日期剔除):
用法: python3 tools/ds_search.py "英文实体词" [条数=8] [--content] [--days 7]
"""
import argparse, datetime as dt, json, re, sys, urllib.parse, urllib.request


def is_fresh(pub_str, max_days):
    if not max_days:
        return True
    if not pub_str:
        return True  # 2026-11-25: 接口改用 date 字段且常为 null, 无日期保留并标「无日期」, 由核源步骤把关
    m = re.search(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', pub_str)
    if not m:
        return True
    try:
        d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return (dt.date.today() - d).days <= max_days
    except Exception:
        return True


FIRSTHAND_DOMAINS = ('x.com', 'twitter.com', 'reddit.com', 'v2ex.com', 'github.com', 'news.ycombinator.com',
                     'community.openai.com', 'forum.cursor.com')


def _deepseek(q, n, content):
    body = {"query": q[:128], "count": n, "need_content": content}
    req = urllib.request.Request("https://api.deepseek.com/v1/tools/search", json.dumps(body).encode('utf-8'),
                                 {"Content-Type": "application/json"})
    out = []
    for r in json.load(urllib.request.urlopen(req, timeout=60)).get("results", []):
        out.append({'score': r.get('rerank_score', 0), 'pub': r.get('published_time') or r.get('date') or '',
                    'title': r.get('title', ''), 'url': r.get('url', ''),
                    'content': r.get('content') or r.get('summary') or ''})
    return out


def _hn(q, n):
    """回退: HN Algolia 免鉴权搜索 (近 30 天)."""
    since = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).timestamp())
    u = ('https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage=' + str(n) + '&query=' + urllib.parse.quote(q)
         + '&numericFilters=created_at_i>' + str(since))
    d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'hark-agent/1.0'}), timeout=30))
    out = []
    for h in d.get('hits', []):
        out.append({'score': float(h.get('points') or 0) / 100, 'pub': (h.get('created_at') or '')[:10],
                    'title': h.get('title', ''),
                    'url': h.get('url') or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                    'content': re.sub(r'<[^>]+>', ' ', h.get('story_text') or '')})
    return out


def _zhipu_mcp(q, n):
    """回退 1: 智谱 Coding Plan 自带的 web_search_prime MCP (走套餐 MCP 额度, 不扣账户余额;
    paas/v4/web_search 那个接口扣余额, 2026-11-25 报 1113, 不用)."""
    u = 'https://open.bigmodel.cn/api/mcp/web_search_prime/mcp'
    base = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}

    def post(body, sid=None):
        h = dict(base)
        if sid:
            h['Mcp-Session-Id'] = sid
        resp = urllib.request.urlopen(urllib.request.Request(u, json.dumps(body).encode('utf-8'), h), timeout=60)
        return resp.headers.get('Mcp-Session-Id'), resp.read().decode('utf-8', 'replace')

    sid, _ = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "hark", "version": "1"}}})
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    _, raw = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "web_search_prime", "arguments": {"search_query": q[:70], "search_recency_filter": "oneWeek"}}}, sid)
    data = [l[5:] for l in raw.splitlines() if l.startswith('data:')]
    txt = json.loads(data[-1])['result']['content'][0]['text']
    items = json.loads(txt)
    if isinstance(items, str):
        items = json.loads(items)
    out = []
    for r in items[:n]:
        c = r.get('content', '')
        m = re.match(r'\s*(\d+\s*(?:小时|天|分钟)前|\d{4}[-年]\d{1,2}[-月]\d{1,2})', c)
        out.append({'score': 1.0, 'pub': m.group(1) if m else '', 'title': r.get('title', ''),
                    'url': r.get('link', ''), 'content': c})
    return out


# 一手官方站点 (官博/官方文档): 无日期也算一手, 与一手社区同等保留 (2026-11-25 14:50 判断补充)
FIRSTHAND_OFFICIAL = ('openai.com', 'anthropic.com', 'claude.com', 'deepmind.google', 'blog.google', 'ai.google.dev',
                      'x.ai', 'deepseek.com', 'qwenlm.github.io', 'moonshot.cn', 'bigmodel.cn', 'cursor.com', 'status.anthropic.com')
# 内容农场 (只作说明与自检用; 逻辑上非一手域名无日期一律剔除)
CONTENT_FARMS = ('baijiahao.baidu.com', 'csdn.net', 'smzdm.com', 'sohu.com', '163.com', 'toutiao.com', 'qq.com', 'sina.com.cn', 'jianshu.com')


def _host_in(url, domains):
    host = urllib.parse.urlsplit(url or '').netloc.lower().split(':')[0]
    return any(host == d or host.endswith('.' + d) for d in domains)


def is_firsthand(url):
    return _host_in(url, FIRSTHAND_DOMAINS) or _host_in(url, FIRSTHAND_OFFICIAL)


def keep(r, max_days):
    """2026-11-25 14:50: 只有一手社区/官方域名允许无日期保留; 百家号/CSDN/smzdm 等内容农场及其它非一手站无日期直接剔除;
    有日期一律按 max_days 过滤."""
    if not r.get('pub'):
        return is_firsthand(r.get('url', ''))
    return is_fresh(r['pub'], max_days)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('query')
    ap.add_argument('count', nargs='?', default='8')
    ap.add_argument('--content', action='store_true')
    ap.add_argument('--days', type=int, default=14, help='仅保留最近 N 天结果 (传 0 不限)')
    ns = ap.parse_args(argv)

    n = int(ns.count) if str(ns.count).isdigit() else 8
    res, src = [], 'deepseek'
    try:
        res = [r for r in _deepseek(ns.query, n, ns.content) if keep(r, ns.days)]
    except Exception as e:
        print(f'# deepseek 搜索出错: {e}', file=sys.stderr)
    if not res:
        src = 'zhipu_mcp'
        try:
            res = [r for r in _zhipu_mcp(ns.query, n) if keep(r, ns.days)]
        except Exception as e:
            print(f'# 智谱 MCP 回退出错: {e}', file=sys.stderr)
    if not res:
        src = 'hn_algolia'
        try:
            res = [r for r in _hn(ns.query, n) if keep(r, ns.days)]
        except Exception as e:
            print(f'# HN 回退出错: {e}', file=sys.stderr)
    if not res:
        print('# 两路搜索都空: 请直接用自带网搜拿原帖 URL, 不许因此空轮')
        return 0
    if src != 'deepseek':
        print(f'# 回退源: {src}')
    for r in res:
        print(f"{r['score']:.2f} | {r['pub'] or '无日期'} | {r['title'][:80]} | {r['url']}")
        if ns.content:
            print(r['content'][:1500], "\n---")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
