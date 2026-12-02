"""stocks-race-24h bot: slow tranched trend entry, staged profit-taking.

Fresh build for stocks-race-24h-20261202-0400 (bars-replay/v1, Python 3.13
standard library only). Trades NVDAX, QQQX, SPYX and TSLAX on 1-minute bars.

Why this shape: a round trip here costs roughly 36 bps once the 10 bps fee,
5 bps slippage and pool impact are counted on both sides, so a bot that
reacts to every minute of noise pays its edge away in fees. This bot trades
slowly and in pieces instead:

  - Entry is tranched. A symbol whose close sits above its 120-bar EMA is
    bought in up to five slices, at least 30 bars apart, sized by recent
    volatility so calmer symbols carry a little more than jumpy ones.
    Later slices are only added while the position is already in profit
    (pyramiding), which keeps the bot from averaging into a falling name.
  - Profit-taking is staged too. Once a position is up 2.25% over its cost
    the bot sells a third of it, then another third at least 15 bars later
    if the gain still holds, and so on. Small final pieces under $5 are
    sold whole instead, so no order falls under the $1 minimum notional.
  - A hard stop sells the whole position at -2.5% from cost. There is no
    other exit: positions the window ends with are flattened by the replay.
  - After a full exit the tranche counter resets, so a symbol that sets up
    again later in the window can be bought again.

Everything is deterministic: no clock, no network, no randomness, and the
float math uses only + - * / so two runs on the same bars agree exactly.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000

# --- strategy constants ---
EMA_SPAN = 120          # trend filter: close above this EMA may be bought
TRANCHES = 5            # slices per symbol position
BUY_GAP_BARS = 30       # minimum bars between two buys of one symbol
PYRAMID_MIN_BPS = 15    # add a slice only while the position gains at least this
TARGET_BPS = 225        # staged profit-taking starts at +2.25% over cost
EXIT_FRACTION = 3       # each staged sell takes one third of what is held
SELL_GAP_BARS = 15      # minimum bars between two staged sells of one symbol
STOP_BPS = 250          # hard stop: sell everything at -2.5% from cost
BASE_WEIGHT_BPS = 2_800  # 28% of starting capital per symbol, before vol tilt
VOL_LEN = 120           # bars in the volatility gauge
VOL_REFERENCE_BPS = 30  # mean absolute 1-bar move that earns the base weight
MIN_SELL_UNITS = 5_000_000   # $5: smaller staged pieces are sold whole
MIN_NOTIONAL_UNITS = 1_000_000  # $1 harness minimum
MAX_SLIPPAGE_BPS = 150


class SymState:
    __slots__ = ("closes", "ema", "bought", "last_buy_seq", "last_sell_seq")

    def __init__(self):
        self.closes = []
        self.ema = None
        self.bought = 0
        self.last_buy_seq = -10**9
        self.last_sell_seq = -10**9

    def push(self, close):
        self.closes.append(close)
        n = len(self.closes)
        if self.ema is None:
            if n >= EMA_SPAN:
                self.ema = sum(float(x) for x in self.closes[-EMA_SPAN:]) / EMA_SPAN
        else:
            k = 2.0 / (EMA_SPAN + 1)
            self.ema = self.ema + k * (float(close) - self.ema)

    def vol_bps(self):
        """Mean absolute 1-bar return over the last VOL_LEN bars, in bps."""
        n = len(self.closes)
        if n <= VOL_LEN:
            return None
        total = 0.0
        for i in range(n - VOL_LEN, n):
            prev = float(self.closes[i - 1])
            if prev > 0:
                total += abs(float(self.closes[i]) / prev - 1.0)
        return int(total / VOL_LEN * BPS)


class Bot:
    def __init__(self):
        self.syms = {}

    def sym(self, name):
        s = self.syms.get(name)
        if s is None:
            s = SymState()
            self.syms[name] = s
        return s

    def gain_bps(self, state, name):
        held = state.positions.get(name)
        if held is None or held.cost <= 0:
            return None
        value = state.value(name, held.qty)
        return int((value - held.cost) * BPS // held.cost)

    def tranche_notional(self, state, name):
        """One slice: base weight tilted by volatility, split over tranches."""
        weight = BASE_WEIGHT_BPS
        vol = self.syms[name].vol_bps()
        if vol is not None and vol > 0:
            weight = BASE_WEIGHT_BPS * VOL_REFERENCE_BPS // max(vol, 10)
            weight = max(BASE_WEIGHT_BPS * 6 // 10, min(BASE_WEIGHT_BPS * 14 // 10, weight))
        start_capital = int(state.hello["capital"]["quote_units"])
        return start_capital * weight // BPS // TRANCHES

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.sym(bar["symbol"]).push(int(bar["c"]))

        if state.warming_up:
            return []

        orders = []
        cash_left = state.cash

        for name in sorted(state.symbols):
            s = self.syms.get(name)
            if s is None or s.ema is None:
                continue
            close = float(s.closes[-1])
            held = state.positions.get(name)
            gain = self.gain_bps(state, name)

            # --- exits first ---
            if held is not None and gain is not None:
                if gain <= -STOP_BPS:
                    orders.append({
                        "side": "sell",
                        "symbol": name,
                        "qty": held.qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    s.bought = 0
                    s.last_sell_seq = state.seq
                    continue
                if gain >= TARGET_BPS and state.seq - s.last_sell_seq >= SELL_GAP_BARS:
                    qty = max(1, held.qty // EXIT_FRACTION)
                    if state.value(name, qty) < MIN_SELL_UNITS:
                        qty = held.qty
                    orders.append({
                        "side": "sell",
                        "symbol": name,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    s.last_sell_seq = state.seq
                    if qty >= held.qty:
                        s.bought = 0
                    continue

            # --- tranched entries ---
            if close <= s.ema:
                continue
            if s.bought >= TRANCHES or state.seq - s.last_buy_seq < BUY_GAP_BARS:
                continue
            if held is not None and (gain is None or gain < PYRAMID_MIN_BPS):
                continue  # only add to a position that is already working
            notional = self.tranche_notional(state, name)
            room = state.weight_room(name)
            notional = min(notional, room, cash_left)
            if notional < MIN_NOTIONAL_UNITS:
                continue
            orders.append({
                "side": "buy",
                "symbol": name,
                "notional_quote_units": notional,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            cash_left -= notional
            s.bought += 1
            s.last_buy_seq = state.seq

        cap = state.hello["caps"]["max_orders_per_bar"]
        return orders[:cap]


_bot = Bot()
makefun_bars.run(_bot.on_batch)
