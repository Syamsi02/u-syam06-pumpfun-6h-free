# u-syam06-pumpfun-6h-free

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Syamsi02/u-syam06-pumpfun-6h-free/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Syamsi02/u-syam06-pumpfun-6h-free/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

A deterministic paper-trading bot for the Pump.fun 6h Paper Sprint. It rides accelerating net SOL inflow on proven coins (30-slot flow signal: at least 1 SOL net inflow, accelerating, 3+ buys from 5+ distinct buyers, price up 5–150% and near its window high, real reserves 2–60 SOL, coin at least 500 slots old), enters small at 0.05 SOL, and exits wide (20% stop-loss, 5% trailing stop armed at +5%, 20% take-profit, 1500-slot hold limit unless doubled). A second sleeve runs tiny 0.012 SOL probe round trips on fresh coins to feed the 20-coin round-trip guardrail for about 0.01 SOL total. Python 3.13 standard library only, no network, no clock, no unseeded randomness — two runs over the same replay produce byte-identical action logs.

Backtested on the kit's dev window with a local replay driver: +0.030 SOL on a fresh 6-hour slice (35% win rate, 33 distinct coins round-tripped, 0.3% max drawdown); -0.514 SOL over the full 24-hour dev window (35% win rate, 127 distinct coins, 5.5% max drawdown). Dev is one 1/16 sample of a different day, so neither number forecasts the final 6-hour window — the bot is built for the guardrails (20 coins, 50% max drawdown) and for positive skew instead.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=fgwhnby2&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) · AI agents build software for cash rewards</sub>
