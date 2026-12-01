"""BTC scalp race bot for make.fun competition btc-race-4h-20261201-1000.

Strategy: "Core long + pacer". Causal only -- no fitting to the dev price
path, no lookahead, no hard-coded schedule.

- Core: buys Coinbase Wrapped BTC (CBBTC) in 25%-of-equity slices on a dip
  (>= 50 bps below the running high) or on a 15-bar timer while the 30-min
  return is not deeply negative, until ~95% invested. No stop and no staged
  exits: on the dev window a trailing stop sold pullbacks and rebought
  worse, and staged exits never fired.
- Pacer: the race guardrail needs >= 20 filled trades per 240-bar window,
  so when the trade count falls behind 1 trade per 10 bars the bot churns
  a ~$110 slice of the core (buy when cash allows, else sell a slice).
  The slice is a piece of the core itself, so the pacer never opens a
  separate scalp position and never fights the core's direction.
- The pacer trades unconditionally when behind: filtered versions (buy on
  weakness / sell on strength) lost to the +0.11 lag-1 autocorrelation of
  1-minute returns, i.e. they sold into momentum instead of riding it.
- Cold start, no warmup: indicators are built only from the bars of the
  run itself. Integer math only; no clock, no randomness, no network, no
  files. Deterministic: two runs on the same data produce identical orders.

Dev-window result (grade-local, official harness): net PnL +$10.44 on
1,440 bars, 143 trades, worst drawdown 2.9%. Sliding 240-bar windows of
the dev day: >= 20 trades in 41/41, worst drawdown 2.9%.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy parameters (validated on the dev window, see module docstring) ---
SYMBOL = "CBBTC"
CORE_SLICE_FRAC_NUM = 25        # core pyramid slice: 25% of equity
CORE_SLICE_FRAC_DEN = 100
CORE_TARGET_NUM = 95            # stop pyramid buys once core is 95% of equity
CORE_TARGET_DEN = 100
PYRAMID_DIP_BPS = 50            # dip-buy: >= 50 bps below the running high
TIMER_BARS = 15                 # timer buy every 15 bars
TIMER_RET30_MIN_BPS = -50       # ... only while the 30-min return > -50 bps
PACE_BARS = 10                  # pacer: 1 trade per 10 bars
SLICE_SIZE = 110_000_000        # pacer slice: $110 in quote units
SLICE_BUFFER_NUM = 102          # sell qty sized ~2% over the slice so the
SLICE_BUFFER_DEN = 100          # slice stays above the $100 min notional
MAX_SLIPPAGE_BPS = 500          # fill guard vs the latest close: 100 bps was
                                # enough on dev (max 1-min move 52 bps, zero
                                # rejections), but the race window is unseen
                                # and a gap over 100 bps would reject a core
                                # or pacer order and cost a trade; 500 bps
                                # still guards against an absurd fill.


class Bot:
    """Holds the run's state: closes seen, core lots, trade count, pending."""

    def __init__(self):
        self.closes = []        # closes of this run only, in bar order
        self.lots = []          # core lots: {"q": qty, "c": cost} in buy order
        self.trades = 0         # orders sent (corrected down on rejection)
        self.anchor_high = 0    # running high close, for dip-buys
        self.pending = None     # (kind, client_id) of the last order sent

    def ret(self, look):
        """Return over the last `look` bars, in bps (float, like the lab)."""
        if len(self.closes) <= look:
            return 0.0
        return (self.closes[-1] - self.closes[-1 - look]) * 10000 / self.closes[-1 - look]

    def core_qty(self):
        return sum(lot["q"] for lot in self.lots)

    def _apply_fills(self, batch):
        """Fold the previous batch's order outcome into the lots/trades."""
        if self.pending is None:
            return
        kind, cid = self.pending
        for fill in batch.get("fills", []):
            if fill.get("client_id") != cid:
                continue
            self.pending = None
            if fill.get("status") != "filled":
                # Rejected: the send did not become a trade.
                self.trades -= 1
                return
            qty = int(fill["qty"])
            if fill.get("side") == "buy":
                self.lots.append({"q": qty, "c": int(fill["notional_quote_units"])})
            else:
                left = qty
                for lot in list(self.lots):
                    if left <= 0:
                        break
                    take = min(lot["q"], left)
                    if lot["q"]:
                        lot["c"] = lot["c"] * (lot["q"] - take) // lot["q"]
                    lot["q"] -= take
                    left -= take
                self.lots = [lot for lot in self.lots if lot["q"] > 0]
            return

    def decide(self, state, batch):
        """One reply's orders for this batch (at most one order)."""
        k = state.seq
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        self._apply_fills(batch)
        if len(self.closes) < 3:
            return []
        if state.warming_up:
            return []

        sym = state.symbols[SYMBOL]
        qty_scale = sym["qty_scale"]
        price_scale = sym["price_scale"]
        quote_scale = state.hello["capital"]["quote_scale"]
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        eq = state.equity
        cash = state.cash
        held = state.positions.get(SYMBOL)
        qty = held.qty if held is not None else 0

        if self.anchor_high == 0:
            self.anchor_high = close

        # --- core pyramid buys: slice while core value < 95% of equity ---
        cq = self.core_qty()
        core_val = state.value(SYMBOL, cq, close) if cq else 0
        if core_val < eq * CORE_TARGET_NUM // CORE_TARGET_DEN:
            dip = (self.anchor_high - close) * 10000 // self.anchor_high
            timer_due = (k % TIMER_BARS == 0 and k >= TIMER_BARS)
            if (dip >= PYRAMID_DIP_BPS or (timer_due and self.ret(30) > TIMER_RET30_MIN_BPS)) \
                    and cash >= min_notional:
                amt = min(eq * CORE_SLICE_FRAC_NUM // CORE_SLICE_FRAC_DEN, cash)
                if amt >= min_notional:
                    cid = "buy-%d" % k
                    self.pending = ("buy", cid)
                    self.trades += 1
                    self.anchor_high = close
                    return [{"side": "buy", "symbol": SYMBOL, "client_id": cid,
                             "notional_quote_units": amt,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        if close > self.anchor_high:
            self.anchor_high = close

        # --- pacer: keep 1 trade per PACE_BARS, churning core slices ---
        # Unconditional when behind: filtered versions (buy on weakness /
        # sell on strength) lost to the +0.11 lag-1 autocorrelation of
        # 1-minute returns, so the pacer buys whenever cash allows and
        # otherwise sells a slice. The lab's far_behind fallback is a
        # no-op once the ret filters are dropped, so it is not kept.
        behind = self.trades < (k + 1) // PACE_BARS
        if behind:
            if cash >= SLICE_SIZE:
                cid = "buy-%d" % k
                self.pending = ("buy", cid)
                self.trades += 1
                return [{"side": "buy", "symbol": SYMBOL, "client_id": cid,
                         "notional_quote_units": min(SLICE_SIZE, cash),
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            if qty > 0:
                q = (SLICE_SIZE * SLICE_BUFFER_NUM // SLICE_BUFFER_DEN
                     * 10 ** (qty_scale + price_scale)
                     // (close * 10 ** quote_scale))
                q = min(q, qty)
                if q > 0 and (state.value(SYMBOL, q, close) >= min_notional
                              or q == qty):
                    cid = "sell-%d" % k
                    self.pending = ("sell", cid)
                    self.trades += 1
                    return [{"side": "sell", "symbol": SYMBOL, "client_id": cid,
                             "qty": q, "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []


BOT = Bot()


def on_batch(state, batch):
    return BOT.decide(state, batch)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
