#!/usr/bin/env python3
"""本地部署 vs 官方 API 回本账计算器 (专治大模型心算显存/卡数/回本年数翻车):
用法示例 (如 Kimi K3 Pro 1000B 开源, 算家里跑 FP8 或 INT4 要几张卡、多少钱、对比 API 多久回本):
  python3 tools/calc_cost.py --params-b 1000 --quant fp8 --api-rmb-per-m 8 --daily-m-tokens 2
输出经过精确四则运算的硬件配置门槛与回本周期摘要, 供写稿直接采用。
"""
import argparse, math


BYTES_PER_PARAM = {'fp16': 2.0, 'bf16': 2.0, 'fp8': 1.0, 'int8': 1.0, 'int4': 0.55, 'q4': 0.55}
DEVICES = [
    ('RTX 4090 (24GB)', 24, 1.5),       # (名称, 单机/单卡GB, 参考单价万元)
    ('RTX 5090 (32GB)', 32, 2.0),
    ('Mac Studio 512GB 顶配', 512, 7.5),
]


def calc_home_setup(params_b, quant='fp8', overhead=1.2, api_rmb_per_m=8.0, daily_m_tokens=2.0):
    q = quant.lower()
    if q not in BYTES_PER_PARAM:
        raise ValueError(f'不支持的精度 {quant}, 可选: {list(BYTES_PER_PARAM)}')
    weight_gb = params_b * BYTES_PER_PARAM[q]
    total_vram_gb = math.ceil(weight_gb * overhead)
    yearly_api_rmb = api_rmb_per_m * daily_m_tokens * 365.0  # 元/年

    plans = []
    for dev_name, unit_gb, unit_wan in DEVICES:
        cnt = math.ceil(total_vram_gb / unit_gb)
        # 消费级显卡单机通常最多插 4-8 张, 超过 8 张需多机集群还不含服务器主板电源成本
        hw_wan = round(cnt * unit_wan, 1)
        payback_years = round((hw_wan * 10000.0) / max(yearly_api_rmb, 1.0), 1)
        plans.append({
            'device': dev_name,
            'count': cnt,
            'min_hw_cost_wan_rmb': hw_wan,
            'payback_years': payback_years,
        })
    return {
        'params_b': params_b,
        'quant': q.upper(),
        'weight_gb': round(weight_gb, 1),
        'min_vram_with_overhead_gb': total_vram_gb,
        'assumed_daily_m_tokens': daily_m_tokens,
        'yearly_api_cost_rmb': round(yearly_api_rmb),
        'plans': plans,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--params-b', type=float, required=True, help='总参数量(单位B, 如 1T 填 1000, 70B 填 70)')
    ap.add_argument('--quant', default='fp8', choices=tuple(BYTES_PER_PARAM.keys()))
    ap.add_argument('--api-rmb-per-m', type=float, default=8.0, help='官方或同级 API 每百万 token 综合均价(人民币元)')
    ap.add_argument('--daily-m-tokens', type=float, default=2.0, help='个人重度使用每天消耗百万 token 数')
    ns = ap.parse_args(argv)

    r = calc_home_setup(ns.params_b, ns.quant, api_rmb_per_m=ns.api_rmb_per_m, daily_m_tokens=ns.daily_m_tokens)
    print(f"=== 本地抱回家算账结果 ({r['params_b']:g}B · {r['quant']}) ===")
    print(f"光权重约占 {r['weight_gb']}GB, 加 20% 上下文开销至少需 {r['min_vram_with_overhead_gb']}GB 显存/统一内存")
    print(f"对照个人每天跑 {r['assumed_daily_m_tokens']:g}M tokens (API 年账单约 ¥{r['yearly_api_cost_rmb']}):")
    for p in r['plans']:
        print(f"  - {p['device']}: 至少需 {p['count']} 张/台 (仅硬件起步约 {p['min_hw_cost_wan_rmb']} 万元, 不算主板电源电费) -> 够调 API 约 {p['payback_years']} 年才回本")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
