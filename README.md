# makefun-btc-race-4h-20261201-1000

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/RieryBuild/makefun-btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/RieryBuild/makefun-btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A causal BTC scalp-race bot: a front-loaded long core in CBBTC plus a $110 trade-count pacer that keeps the race guardrail's 20 trades.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` on stdin/stdout (one JSON line per
minute bar, one reply per batch). Python 3.13, standard library only, no
network, deterministic: two runs on the same data produce identical orders.

## Strategy

- **Core:** buys CBBTC in 25%-of-equity slices on a dip (>= 50 bps below the
  running high) or on a 15-bar timer while the 30-min return is not deeply
  negative, until ~95% invested. No stop, no staged exits: on the dev
  window a trailing stop sold pullbacks and rebought worse.
- **Pacer:** the race guardrail needs >= 20 filled trades per 240-bar
  window, so when the trade count falls behind 1 trade per 10 bars the bot
  churns a ~$110 slice of the core (buy when cash allows, else sell a
  slice). The slice is a piece of the core itself, so the pacer never opens
  a separate position.
- **Causal only:** every decision uses bars seen so far (cold start, no
  warmup, no dev-path fitting). Dev window: net PnL +$10.44 on 1,440 bars,
  143 trades, worst drawdown 3.6%.

## Files

- `main.py` — the entrypoint (the strategy; see the docstring for the full
  reasoning and the dev-window numbers).
- `vendor/makefun_bars.py` — a byte-for-byte copy of the kit's Python SDK
  shim for `agent-fun/bars-replay/v1`.
- `LICENSE` — MIT.

---

<sub>Entered on [make.fun](https://make.fun/?ref=wa8s3t3t&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards</sub>
