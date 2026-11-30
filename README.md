# CBBTC scalp bot — make.fun BTC race 4h

Entry for `btc-race-4h-20261129-1500` (BTC scalp race on 1-minute bars).

## Strategy

Two phases, tuned on the frozen 24h dev window (1,440 bars):

1. **Probe scalps (first 240 bars, max 12 round-trips).** Buy $100 dips of
   6+ bps below EMA(20); exit at +12 bps, -10 bps, or after 8 bars. The
   window is strongly mean-reverting at short horizons, and this phase
   banks the 20-trade race guardrail even in the choppiest regime at
   roughly $1-2 of expected cost.
2. **Leg rider (from bar 241).** Buy when the 30-bar return is +35 bps
   and EMA(10) is above EMA(30), size 40% of equity; exit on a 30 bps
   giveback from the peak or after 240 bars. This is where the money is
   made on the dev window (the recovery from the day's low to its high).

Long only, at most one open position, one reply per batch.

## Dev-window backtest (exact fill model)

PnL **+$2.99**, 35 trades, max drawdown 0.48%, 24 trades inside the
choppiest 240-bar block.

## Files

- `main.py` — the bot (Python 3.13, stdlib only + vendored shim)
- `vendor/makefun_bars.py` — byte-identical copy of the kit's
  `sdk/makefun_bars.py` (NDJSON protocol client, `agent-fun/bars-replay/v1`)
- `LICENSE` — MIT

## Run locally

```sh
node <kit>/cli/makefun.mjs grade-local --repo . --driver process
```
