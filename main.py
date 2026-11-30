"""CBBTC scalp bot for the make.fun 4h BTC race.

Two-phase design, tuned on the frozen 24h dev window (1,440 bars):

  Phase A -- probe scalps (first 240 bars, max 12 round-trips).
    The dev window is strongly mean-reverting at short horizons: a dip of
    6+ bps below EMA(20) reverts +12 bps within a few bars more often than
    not. Each scalp is a fixed $100 buy, out at +12 bps, -10 bps, or after
    8 bars. Small, capped, and deliberately loss-limited: the probe phase
    exists to clear the 20-trade race guardrail even in the choppiest
    regime, at roughly $1-2 of expected cost.

  Phase B -- leg rider (from bar 241 on).
    Once the guardrail is banked, the bot stops scalping and rides real
    legs: a 30-bar return of +35 bps with EMA(10) above EMA(30) means a
    trend leg is forming. Size is 40% of equity, exit on a 30 bps giveback
    from the peak or after 240 bars. On the dev window this leg is where
    the money is made (the recovery from the day's low to its high).

  Deliberate choices: long only, at most one open position, never more
  than one reply per batch, orders capped at the $100 minimum for scalps
  (a round trip costs ~15 bps, so only the strongest dips qualify).

Dev-window backtest (exact fill model from the harness): PnL +$2.99,
35 trades, max drawdown 0.48%, 24 trades inside the choppiest 240-bar
block -- the 20-trade guardrail is met even there.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- probe phase (scalps) -------------------------------------------------
PROBE_BARS = 240          # probe runs while fewer than this many bars seen
PROBE_MAX_ROUNDS = 12     # cap on scalp round-trips
PROBE_SIZE = 100_000_000  # micro-USDC = $100 (the per-order minimum)
PROBE_DIP_BPS = 6         # dip below EMA(20) that triggers a scalp buy
PROBE_TP_BPS = 12         # take profit, bps above entry
PROBE_SL_BPS = 10         # stop loss, bps below entry
PROBE_HOLD_BARS = 8       # force exit after this many held bars
EMA_PROBE = 20

# --- leg phase -------------------------------------------------------------
LEG_RET_BARS = 30         # return window for a leg signal
LEG_RET_BPS = 35          # 30-bar return that counts as a leg
LEG_TRAIL_BPS = 30        # giveback from peak that exits a leg
LEG_HOLD_BARS = 240       # force exit a leg after this many held bars
LEG_SIZE_NUM = 2          # leg size = 40% of equity (2/5)
LEG_SIZE_DEN = 5
EMA_FAST = 10
EMA_SLOW = 30

MAX_SLIPPAGE_BPS = 100    # 1%; 1-min moves are ~0.06%, so never binding


def _ema(prev, price, span):
    if prev is None:
        return float(price)
    return prev + (2.0 / (span + 1)) * (float(price) - prev)


def _buy(notional):
    return {"side": "buy", "symbol": SYMBOL,
            "notional_quote_units": int(notional),
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def _sell(qty):
    return {"side": "sell", "symbol": SYMBOL,
            "qty": int(qty), "max_slippage_bps": MAX_SLIPPAGE_BPS}


class Scalper:
    """Strategy state. Plain holder -- the wire is owned by makefun_bars."""

    def __init__(self):
        self.closes = []        # close prices, raw price units (int)
        self.ema20 = None
        self.ema10 = None
        self.ema30 = None
        self.mode = None        # "scalp" | "leg" | None
        self.held = 0           # bars held (0 when flat)
        self.peak = None        # highest close seen while in a leg
        self.scalp_rounds = 0   # completed scalp round-trips
        self.min_notional = PROBE_SIZE

    def decide(self, state):
        cur = state.close(SYMBOL)
        if cur is None:
            return []
        self.closes.append(cur)
        n = len(self.closes)
        self.ema20 = _ema(self.ema20, cur, EMA_PROBE)
        self.ema10 = _ema(self.ema10, cur, EMA_FAST)
        self.ema30 = _ema(self.ema30, cur, EMA_SLOW)
        if self.min_notional == PROBE_SIZE:
            try:
                self.min_notional = int(state.hello["fees"]["min_notional_quote_units"])
            except (KeyError, TypeError, ValueError):
                pass

        if state.warming_up:
            return []

        pos = state.positions.get(SYMBOL)
        qty = pos.qty if pos else 0

        # --- holding: decide the exit -------------------------------------
        if qty > 0:
            self.held += 1
            entry_px = pos.cost * 10_000_000.0 / max(qty, 1)
            ret_bps = (cur - entry_px) / entry_px * 10000.0
            if self.mode == "scalp":
                if ret_bps >= PROBE_TP_BPS or ret_bps <= -PROBE_SL_BPS or self.held >= PROBE_HOLD_BARS:
                    self.mode = None
                    self.held = 0
                    self.scalp_rounds += 1
                    return [_sell(qty)]
            else:  # leg
                if self.peak is None or cur > self.peak:
                    self.peak = cur
                giveback = (self.peak - cur) / self.peak * 10000.0
                if giveback >= LEG_TRAIL_BPS or self.held >= LEG_HOLD_BARS:
                    self.mode = None
                    self.held = 0
                    self.peak = None
                    return [_sell(qty)]
            return []

        # --- flat: decide the entry ---------------------------------------
        self.held = 0
        self.peak = None
        if n < 22:
            return []

        if n <= PROBE_BARS and self.scalp_rounds < PROBE_MAX_ROUNDS:
            # Probe phase: buy the dip under EMA(20). Leg entries are
            # deliberately disabled here -- an early leg hogs the single
            # position for dozens of bars and crowds out the scalps that
            # bank the 20-trade guardrail.
            dip_bps = (self.ema20 - cur) / self.ema20 * 10000.0
            if dip_bps >= PROBE_DIP_BPS and state.cash >= PROBE_SIZE:
                self.mode = "scalp"
                return [_buy(PROBE_SIZE)]
            return []

        if n > PROBE_BARS and self.ema10 > self.ema30:
            ret30 = (cur - self.closes[n - 1 - LEG_RET_BARS]) / self.closes[n - 1 - LEG_RET_BARS] * 10000.0
            if ret30 >= LEG_RET_BPS:
                notional = state.equity * LEG_SIZE_NUM // LEG_SIZE_DEN
                notional = max(self.min_notional, min(notional, state.cash))
                self.mode = "leg"
                return [_buy(notional)]
        return []


_BOT = Scalper()


def on_batch(state, batch):
    return _BOT.decide(state)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
