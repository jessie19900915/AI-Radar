# AI 热点雷达

每小时跑一次：拉源头号的新帖 → 去掉看过的、自己发过的 → DeepSeek 判断 → 有值得写的就开 issue 指派给你。

- 改源头号：`config/sources.txt`
- 改同行博主：`config/peers.txt`
- 改判断规则和短稿口吻：`config/rules.md`
- 改每次最多报几条、用哪个模型：`config/settings.json`
- 改频率：`.github/workflows/radar.yml` 里的 cron
- 手动跑：Actions → AI 热点雷达 → Run workflow（填 lookback_hours 可以强制看最近几小时）
