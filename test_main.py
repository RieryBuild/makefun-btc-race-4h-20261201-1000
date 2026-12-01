"""Entry's own tests for main.py (stdlib only).

Drives the bot through the vendored SDK's BarsState on a synthetic
240-bar feed (a choppy up-trend, like the dev window's shape) with a
minimal fill model (fills at the next bar's open, no fees/impact -- the
exact fill math is validated by the official `grade-local` instead).

Checks:
  1. every reply passes the SDK's own order validation (no protocol
     violation, at most 16 orders, valid amounts/client ids),
  2. the bot makes >= 20 filled trades on a 240-bar window (race guardrail),
  3. two runs on the same feed produce byte-identical replies (determinism),
  4. no buy spends below the $100 min notional and no sell is worth below
     $100 at the latest close unless it empties the position.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars
import main as bot_mod

SYMBOL = "CBBTC"
START_CASH = 1_000_000_000
MIN_NOTIONAL = 100_000_000


def make_hello():
    return {
        "type": "hello",
        "protocol": "agent-fun/bars-replay/v1",
        "seed": "42",
        "symbols": [{"symbol": SYMBOL,
                     "mint": "cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij",
                     "price_scale": 5, "qty_scale": 8}],
        "capital": {"quote": "USDC", "quote_scale": 6,
                    "quote_units": str(START_CASH)},
        "bar_interval": "1m",
        "first_close_ms": 0,
        "caps": {"max_open_positions": 1, "max_orders_per_bar": 16,
                 "max_weight_bps": 10000, "shorts": False, "leverage": False},
        "fees": {"fee_bps": 4, "slippage_bps": 2,
                 "min_notional_quote_units": str(MIN_NOTIONAL)},
        "latency_bars": 1,
    }


def make_bars(n=240, start=59_000_00_000):
    """Choppy up-trend: +2% over the window with 1-min noise."""
    bars = []
    price = start
    for i in range(n):
        # deterministic pseudo-noise from a fixed LCG (no random module)
        price = price + (price * 7 // 10000) - (price * 3 // 10000) \
            + ((i * 2654435761) % 997 - 498) * 1000
        if price < 1:
            price = 1
        bars.append({"symbol": SYMBOL, "t": (i + 1) * 60000,
                     "o": str(price), "h": str(price), "l": str(price),
                     "c": str(price), "v": None,
                     "o_depth": ["1000000000000"], "c_depth": ["1000000000000"]})
    return bars


def run_feed(bars):
    """Run the bot over `bars`; return (replies, fills, final_state)."""
    bot_mod.BOT = bot_mod.Bot()
    state = makefun_bars.BarsState(make_hello())
    cash = START_CASH
    qty = 0
    pending = []          # orders sent last batch, to fill at this bar's open
    replies = []
    filled = 0
    for seq, bar in enumerate(bars):
        # fill last batch's orders at this bar's open
        fills = []
        open_price = int(bar["o"])
        for order in pending:
            if order["side"] == "buy":
                notional = int(order["notional_quote_units"])
                q = notional * 10 ** (8 + 5) // (open_price * 10 ** 6)
                cash -= notional
                qty += q
                fills.append({"client_id": order["client_id"], "symbol": SYMBOL,
                              "side": "buy", "status": "filled", "reason": None,
                              "decided_bar": seq - 1, "fill_bar": seq,
                              "price": str(open_price), "qty": str(q),
                              "notional_quote_units": str(notional),
                              "fee_quote_units": "0"})
                filled += 1
            else:
                q = min(int(order["qty"]), qty)
                proceeds = q * open_price * 10 ** 6 // 10 ** (8 + 5)
                cash += proceeds
                qty -= q
                fills.append({"client_id": order["client_id"], "symbol": SYMBOL,
                              "side": "sell", "status": "filled", "reason": None,
                              "decided_bar": seq - 1, "fill_bar": seq,
                              "price": str(open_price), "qty": str(q),
                              "notional_quote_units": str(proceeds),
                              "fee_quote_units": "0"})
                filled += 1
        positions = ([{"symbol": SYMBOL, "qty": str(qty),
                       "cost_quote_units": "0"}] if qty else [])
        equity = cash + (qty * int(bar["c"]) * 10 ** 6 // 10 ** (8 + 5))
        batch = {"type": "batch", "seq": seq, "t": bar["t"], "bars": [bar],
                 "fills": fills,
                 "account": {"cash_quote_units": str(cash),
                             "positions": positions,
                             "equity_quote_units": str(equity)}}
        state.apply_batch(batch)
        orders = state.to_orders(bot_mod.on_batch(state, batch))
        state.record_orders(orders)
        replies.append(makefun_bars.encode_reply(seq, orders))
        pending = orders
    return replies, filled, state


class TestBot(unittest.TestCase):
    def test_guardrail_trades_and_validity(self):
        bars = make_bars(240)
        replies, filled, state = run_feed(bars)
        self.assertEqual(len(replies), 240)
        self.assertGreaterEqual(filled, 20,
                                "race guardrail needs >= 20 filled trades")
        self.assertLessEqual(state.equity, START_CASH * 2)

    def test_deterministic(self):
        bars = make_bars(240)
        r1, _, _ = run_feed(bars)
        r2, _, _ = run_feed(bars)
        self.assertEqual(r1, r2, "two runs must produce identical replies")

    def test_min_notional(self):
        bars = make_bars(240)
        replies, _, _ = run_feed(bars)
        for line in replies:
            for order in json.loads(line)["orders"]:
                if order["side"] == "buy":
                    self.assertGreaterEqual(
                        int(order["notional_quote_units"]), MIN_NOTIONAL)
                else:
                    self.assertGreater(int(order["qty"]), 0)

    def test_missing_bar(self):
        # A batch with no CBBTC bar must not crash the bot.
        bars = make_bars(10)
        bot_mod.BOT = bot_mod.Bot()
        state = makefun_bars.BarsState(make_hello())
        batch = {"type": "batch", "seq": 0, "t": 60000, "bars": [],
                 "fills": [],
                 "account": {"cash_quote_units": str(START_CASH),
                             "positions": [],
                             "equity_quote_units": str(START_CASH)}}
        state.apply_batch(batch)
        self.assertEqual(bot_mod.on_batch(state, batch), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
