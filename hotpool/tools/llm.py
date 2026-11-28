"""统一大模型调用网关 (消除各脚本重复粘贴与死代码; 支持测试注入 MOCK_FN)."""
import json, re, subprocess, time
import hardrules

MOCK_FN = None
CALL_LOG = None  # 测试用: 设为 list 时记录每次调用的 (model, fast)


def _gem(msgs):
    log_p = hardrules.playbook_dir() / 'hydrogen_usage.log'
    log_p.parent.mkdir(parents=True, exist_ok=True)
    sysm = '\n'.join(m['content'] for m in msgs if m['role'] == 'system')
    body = {
        "contents": [{"role": "user" if m['role'] == 'user' else "model", "parts": [{"text": m['content']}]}
                     for m in msgs if m['role'] != 'system'],
        "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}, "maxOutputTokens": 4000},
    }
    if sysm:
        body["systemInstruction"] = {"parts": [{"text": sysm}]}
    for i in range(2):
        if i == 1:
            time.sleep(6)
        cmd = [
            'curl', '-s', '-m', '140',
            'https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent',
            '-H', 'Content-Type: application/json', '-d', '@-'
        ]
        p = subprocess.run(cmd, input=json.dumps(body), capture_output=True, text=True, encoding='utf-8', errors='replace')
        try:
            d = json.loads(p.stdout)
            u = d.get('usageMetadata', {})
            if 'error' in d:
                with log_p.open('a', encoding='utf-8') as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M')} ERR {d['error'].get('code')} {d['error'].get('status')}\n")
                continue
            with log_p.open('a', encoding='utf-8') as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M')} google in={u.get('promptTokenCount',0)} out={u.get('candidatesTokenCount',0)}\n")
            c = ''.join(x.get('text', '') for x in d['candidates'][0]['content']['parts'] if not x.get('thought')).strip()
            if c:
                return c
        except Exception:
            pass
    return ''


def call(model, msgs, sess='', fast=False):
    """fast=True = 轻量思考档 (2026-11-25 14:50, 只给机械核对步骤用): 千问 thinking_budget=1024 /
    DeepSeek reasoning_effort=low / 智谱 thinking disabled. 写稿、角度、总编 Taste Gate 不传, 保持原深度."""
    if CALL_LOG is not None:
        CALL_LOG.append((model, bool(fast)))
    if MOCK_FN is not None:
        return MOCK_FN(model, msgs, sess)
    # hotpool: 全部改走 DeepSeek 官方接口 (key 从环境变量 DEEPSEEK_API_KEY 读; 沙盒里由 Hark 注入)
    import os as _os
    _k = _os.environ.get('DEEPSEEK_API_KEY', '')
    _oc = _os.environ.get('OPENCODE_KEY', '')
    if _oc and not _k:  # GitHub 上没配官方 key 时, 用仓库已有的 OpenCode Go 里的 DeepSeek
        url = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
        hdr = ['-H', f'Authorization: Bearer {_oc}', '-H', f'x-opencode-session: {sess or "hotpool"}']
        body = {"model": "deepseek-v4.1-flash", "messages": msgs, "max_tokens": 8000,
                "thinking": {"type": "enabled"}, "reasoning_effort": "low" if fast else "high"}
    else:
        url = 'https://api.deepseek.com/chat/completions'
        hdr = ['-H', f'Authorization: Bearer {_k}'] if _k else []
        body = {"model": _os.environ.get('DEEPSEEK_MODEL', 'deepseek-flash'), "messages": msgs, "max_tokens": 8000,
                "reasoning_effort": "low" if fast else "high"}
    return _post(model, url, hdr, body)
    if model == 'gemini-4-hydrogen':
        return _gem(msgs)
    if model.startswith('qwen'):
        url, hdr = 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions', []
        body = {"model": model, "messages": msgs, "max_tokens": 12000, "enable_thinking": True, "thinking_budget": 1024 if fast else 8192}
    elif model.startswith('glm'):
        url, hdr = 'https://open.bigmodel.cn/api/paas/v4/chat/completions', []
        body = {"model": model, "messages": msgs, "max_tokens": 12000, "thinking": {"type": "disabled" if fast else "enabled"}}
    else:
        url = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
        hdr = ['-H', f'x-opencode-session: {sess}', '-A', 'hark-agent/1.0']
        body = {"model": model, "messages": msgs, "max_tokens": 12000}
        if model.startswith('deepseek'):
            # 2026-11-25 实测: Go 网关对 deepseek-v4.1-flash 认 thinking/reasoning_effort, 推理 token 真实产生
            body.update({"thinking": {"type": "enabled"}, "reasoning_effort": "low" if fast else "high"})  # 用户 11-25 11:19: max 易过度思考, 回 high
    return _post(model, url, hdr, body)


def _post(model, url, hdr, body):
    for i in range(2):
        if i and RETRY_SLEEP:
            time.sleep(RETRY_SLEEP)  # 2026-11-25: 重试前喘口气, 别连环打满限流
        p = subprocess.run(['curl', '-s', '-m', '150', url, '-H', 'Content-Type: application/json', *hdr, '-d', '@-'],
                           input=json.dumps(body), capture_output=True, text=True, encoding='utf-8', errors='replace')
        try:
            c = json.loads(p.stdout)['choices'][0]['message']['content'].strip()
            if c:
                return c
            _log_err(model, 'EmptyContent: 返回内容为空')
        except Exception as e:
            out = (getattr(p, 'stdout', '') or '').strip().replace('\n', ' ')
            _log_err(model, f"{type(e).__name__}: {e}" + (f" | {out}" if out else ' | (无输出, 可能超时/断网)'))
    return ''


RETRY_SLEEP = 2  # verify/测试可改 0
ERR_LOG_KEEP = 200
_SECRET_RE = re.compile(r'(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+\S+|[A-Za-z0-9]{32,}\.[A-Za-z0-9]{8,})')


def err_log_path():
    return hardrules.work_dir() / 'llm_err.log'


def _log_err(model, msg):
    """一行简短错误 (时间 模型 异常类型:消息前200字, 打码疑似密钥), 只留最近 200 行; 自身出错不影响主流程."""
    try:
        msg = _SECRET_RE.sub('***', ' '.join(str(msg).split()))[:200]
        p = err_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = p.read_text(encoding='utf-8', errors='replace').splitlines() if p.exists() else []
        lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {model} {msg}")
        p.write_text('\n'.join(lines[-ERR_LOG_KEEP:]) + '\n', encoding='utf-8')
    except Exception:
        pass


POOL = (('deepseek-v4.1-flash', 'vekn-ds'),)


def pick_call(prompt, avoid='', system='', fast=False):
    avoid_set = {x.strip() for x in avoid.split(',') if x.strip()}
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    for m, sess in POOL:
        if m in avoid_set:
            continue
        r = call(m, msgs, sess, fast=fast)
        if r:
            return m, r
    return '', ''
