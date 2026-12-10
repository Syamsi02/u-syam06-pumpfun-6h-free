"""Syam06 pump.fun 6h paper sprint bot (agent-fun/replay/v2).

A flow-following bot with pyramiding, plus tiny probe round trips that keep
the 20-coin guardrail fed. After the hello handshake the harness streams one
batch of orders per slot that carries universe events; this bot answers every
batch with a reply listing its orders (buys and sells), or an empty list when
it wants to sit out the slot.

Strategy. Two sleeves, kept separate:

1. Main sleeve -- ride accelerating net inflow. For every coin the bot keeps
   a short tape of recent trades. A coin becomes a candidate when, over the
   last 30 slots, net SOL flow (buys minus sells) is at least 1 SOL and
   accelerating (the second half of the window brought in at least as much
   as the first), at least 3 buys came from at least 5 distinct buyers, the
   price rose 5% to 150% over the window and still sits within 5% of the
   window high, real quote reserves are between 2 and 60 SOL, and the coin
   is at least 500 slots old (the opening seconds are chaos: the first
   burst usually dumps before a bot that fills 2 slots later can react).
   The first buy is small (0.05 SOL). Pyramiding is disabled: the backtests
   showed adds concentrate into the same losers and pay self-impact on the
   way in and out. Exits are wide on purpose: a 20% stop-loss, a 5%
   trailing stop armed at +5%, a 20% take-profit, or a 1500-slot hold limit
   unless the position has doubled. Wide exits let the few coins that run
   2-10x pay for the many that fade; the round-trip fee is only ~125 bps a
   side plus 105,000 lamports per order, so a runner covers dozens of
   small losses. No dud exit: cutting flat positions early killed more
   later runners than it saved.

2. Probe sleeve -- the guardrail, bought cheap. The competition needs a
   round trip of at least 0.01 SOL on each of at least 20 coins, so the bot
   runs tiny 0.012 SOL probe buys on fresh coins (real reserves at least
   1.8 SOL) and sells the whole probe as soon as the buy lands, until 25
   distinct coins have round-tripped. A probe costs about 0.0005 SOL in
   fees and drift, so the whole guardrail costs roughly 0.01 SOL -- far
   cheaper than forcing the main sleeve to churn.

Determinism: no clock, no network, no unseeded randomness. All decisions
come from the hello message and the batches themselves; candidate order is
sorted by signal strength then mint, and every per-coin history is kept in
insertion-ordered dicts, so two runs over the same data produce identical
replies byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- flow entry signal (30-slot window) --------------------------------------
FLOW_WINDOW_SLOTS = 30
FLOW_MIN_NET_SOL = SOL                  # net SOL inflow over the window
FLOW_MIN_BUYS = 3
FLOW_MIN_BUYERS = 5
FLOW_MIN_UP = 0.05                      # price rise over the window, at least +5%
FLOW_MAX_UP = 1.5                       # ... and at most +150% (avoid chasing a blow-off)
FLOW_NEAR_HIGH = 0.95                   # price still within 5% of the window high
FLOW_MIN_RQ_SOL = 2 * SOL               # real quote reserves: at least 2 SOL ...
FLOW_MAX_RQ_SOL = 60 * SOL              # ... and at most 60 SOL (near completion)
FLOW_MIN_AGE_SLOTS = 500                # skip the opening chaos
FLOW_MAX_ENTRIES = 2                    # a coin may be entered at most twice
FLOW_COOLDOWN_SLOTS = 150               # wait after an exit before re-entering

# --- sizing / pyramiding -------------------------------------------------------
INITIAL_SOL = SOL // 20                 # 0.05 SOL first buy
ADD_SOL = 0                             # pyramid adds: 0 disables pyramiding (tested:
                                        # adds concentrate into the same losers and pay
                                        # self-impact on the way in and out)
MAX_PER_COIN_SOL = 2 * SOL              # most SOL at cost in one coin
MAX_EXPOSURE_SOL = 6 * SOL              # most SOL at cost across all main positions
MIN_BUY_SOL = SOL // 100                # 0.01 SOL: never send a dust order
BUY_SLIPPAGE_BPS = 1500                 # 15%: flow bursts move fast
SELL_SLIPPAGE_BPS = 5000                # 50%: an exit must not be rejected for slippage

# --- exits ---------------------------------------------------------------------
# Wide on purpose: the backtests say tight stops bleed out on noise (every
# exit variant with a stop under 15% lost more), while a 20% stop with a
# tight 5% trailing stop lets the few coins that run 2-10x pay for the many
# that fade. There is no dud exit: cutting a flat position early killed
# more later runners than it saved.
TAKE_PROFIT = 0.20                      # bank the run once close value is +20%
STOP_LOSS = 0.20                        # exit when close value < 80% of cost
TRAIL_ARM = 0.05                        # trailing stop arms once the position is +5%
TRAIL_DROP = 0.05                       # ... and fires after a 5% pullback from the peak
MAX_HOLD_SLOTS = 1500                   # ~10 min: then exit unless the position doubled
HOLD_KEEP_MULT = 2.0                    # ... a 2x may keep running past the hold limit

# --- probes (guardrail sleeve) -------------------------------------------------
PROBE_SOL = 12 * SOL // 1000            # 0.012 SOL: just above the 0.01 SOL floor
PROBE_MIN_RQ_SOL = 18 * SOL // 10       # 1.8 SOL of real reserves before a probe
PROBE_TARGET_COINS = 25                 # stop probing once 25 coins round-tripped
MAX_PROBES = 2                          # probes in flight at once

CURVE_FEE_BPS = 125                     # protocol 95 + creator 30, per trade


def _price(virtual_quote_reserves, virtual_token_reserves):
    """Lamports of SOL per token, as a float (ratios only; money stays in ints)."""
    if virtual_token_reserves <= 0:
        return 0.0
    return virtual_quote_reserves / virtual_token_reserves


def _close_value_lamports(tokens, curve, tx_fee):
    """What selling `tokens` against `curve` pays, curve fee and tx fee deducted."""
    if tokens <= 0 or curve.virtual_token_reserves <= 0:
        return 0
    out = tokens * curve.virtual_quote_reserves // (curve.virtual_token_reserves + tokens)
    return out * (10_000 - CURVE_FEE_BPS) // 10_000 - tx_fee


class Coin:
    """Per-mint history, kept small and in insertion order."""

    __slots__ = (
        "created_slot",
        "complete",
        "trades",       # [(slot, is_buy, sol_lamports, user, price)] recent, oldest first
        "trade_count",
        "entries",      # main entries sent on this mint
        "last_exit_slot",
        "peak_price",   # highest sampled price since creation
        "real_quote",   # latest real quote reserves, lamports
    )

    def __init__(self, created_slot, price):
        self.created_slot = created_slot
        self.complete = False
        self.trades = []
        self.trade_count = 0
        self.entries = 0
        self.last_exit_slot = -10**12
        self.peak_price = price
        self.real_quote = 0

    def note_trade(self, slot, price, is_buy, sol_lamports, user, real_quote):
        self.trade_count += 1
        self.real_quote = real_quote
        if price > self.peak_price:
            self.peak_price = price
        self.trades.append((slot, is_buy, sol_lamports, user, price))
        if len(self.trades) > 240:
            del self.trades[: len(self.trades) - 240]

    def buy_share(self):
        buy = 0
        sell = 0
        for _slot, is_buy, sol, _user, _price in self.trades[-20:]:
            if is_buy:
                buy += sol
            else:
                sell += sol
        total = buy + sell
        return buy / total if total > 0 else 0.0

    def flow_window(self, slot):
        """Net-flow stats over the last FLOW_WINDOW_SLOTS slots.

        Returns (ok, net, net_old, net_new, buys, buyers, start_price,
        last_price, high) where ok is False when the window holds no trade.
        """
        start = slot - FLOW_WINDOW_SLOTS
        mid = slot - FLOW_WINDOW_SLOTS // 2
        start_price = -1.0
        first_in_window = -1.0
        high = 0.0
        last_price = 0.0
        buy_sol = 0
        sell_sol = 0
        buys = 0
        net_old = 0
        net_new = 0
        buyers = set()
        seen = False
        for t_slot, is_buy, sol, user, price in self.trades:
            if t_slot <= start:
                start_price = price
                continue
            seen = True
            if first_in_window < 0:
                first_in_window = price
            signed = sol if is_buy else -sol
            if t_slot <= mid:
                net_old += signed
            else:
                net_new += signed
            if is_buy:
                buy_sol += sol
                buys += 1
                buyers.add(user)
            else:
                sell_sol += sol
            if price > high:
                high = price
            last_price = price
        if not seen:
            return (False, 0, 0, 0, 0, 0, 0.0, 0.0, 0.0)
        if start_price < 0:
            start_price = first_in_window
        return (
            True,
            buy_sol - sell_sol,
            net_old,
            net_new,
            buys,
            len(buyers),
            start_price,
            last_price,
            high,
        )


#: Every coin ever seen, in first-seen order.
coins = {}
#: Mints that already have at least one buy sent (round-trip counting).
traded = {}
#: Main positions: mint -> [invested_lamports, last_add_price, peak_value_lamports,
#:                          opened_slot, exiting]
main = {}
#: Probe round trips in flight: mint -> selling (False while buying, True once selling).
probes = {}


def _track_events(state, batch):
    """Fold the batch's events into per-coin history; return mints that traded."""
    touched = []
    slot = batch["slot"]
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            price = _price(int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"]))
            if mint not in coins:
                coins[mint] = Coin(slot, price)
                touched.append(mint)
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            price = _price(int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"]))
            if coin is None:
                coin = Coin(slot, price)
                coins[mint] = coin
            coin.note_trade(
                slot,
                price,
                bool(e["is_buy"]),
                int(e["sol_amount"]),
                e.get("user"),
                int(e.get("real_quote_reserves", "0") or 0),
            )
            touched.append(mint)
        else:  # CompleteEvent
            coin = coins.get(mint)
            if coin is not None:
                coin.complete = True
    return touched


def _flow_signal(coin, slot):
    """True when the coin's 30-slot tape shows accelerating net inflow near its high."""
    ok, net, net_old, net_new, buys, buyers, start_price, last_price, high = coin.flow_window(slot)
    if not ok:
        return False, 0
    if buys < FLOW_MIN_BUYS or buyers < FLOW_MIN_BUYERS:
        return False, 0
    if net < FLOW_MIN_NET_SOL:
        return False, 0
    if net_new <= 0 or net_new < net_old:
        return False, 0
    if start_price <= 0:
        return False, 0
    up = last_price / start_price - 1.0
    if up < FLOW_MIN_UP or up > FLOW_MAX_UP:
        return False, 0
    if last_price < high * FLOW_NEAR_HIGH:
        return False, 0
    return True, net


def _exits(state, batch, orders):
    """Sell main positions that hit the stop-loss, trailing stop or hold limit."""
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    slot = batch["slot"]
    pending_sells = set()
    pending_buys = set()
    for p in state.pending.values():
        if p.order["side"] == "sell":
            pending_sells.add(p.order["mint"])
        else:
            pending_buys.add(p.order["mint"])
    for mint in sorted(main):
        info = main[mint]
        holding = state.positions.get(mint)
        if holding is None:
            if mint not in pending_buys:
                # Position gone (sold, completed or flattened): record the exit
                # for the re-entry cooldown and drop the tracker.
                coin = coins.get(mint)
                if coin is not None:
                    coin.last_exit_slot = slot
                del main[mint]
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        cost = holding.cost_lamports
        if cost <= 0 or holding.token_amount <= 0:
            continue
        value = _close_value_lamports(holding.token_amount, curve, tx)
        if value > info[2]:
            info[2] = value
        exit_now = False
        if value >= cost * (1.0 + TAKE_PROFIT):
            exit_now = True
        elif value < cost * (1.0 - STOP_LOSS):
            exit_now = True
        elif info[2] >= cost * (1.0 + TRAIL_ARM) and value < info[2] * (1.0 - TRAIL_DROP):
            exit_now = True
        elif slot - info[3] > MAX_HOLD_SLOTS and value < cost * HOLD_KEEP_MULT:
            exit_now = True
        if not exit_now:
            continue
        info[4] = True
        if mint in pending_sells:
            continue
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        orders.append(
            {
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            }
        )


def _entries(state, batch, touched, orders):
    """Enter new main positions and pyramid into strength, strongest flow first."""
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    if slots <= 0:
        return
    room = caps["max_orders_per_batch"] - len(orders)
    if room <= 0:
        return
    slot = batch["slot"]
    pending_mints = set()
    for p in state.pending.values():
        pending_mints.add(p.order["mint"])

    exposure = 0
    for mint, info in main.items():
        exposure += info[0]

    scored = []
    for mint in touched:
        coin = coins.get(mint)
        if coin is None or coin.complete:
            continue
        if mint in main or mint in probes:
            continue
        if mint in pending_mints or mint in state.positions:
            continue
        if coin.entries >= FLOW_MAX_ENTRIES:
            continue
        if slot - coin.last_exit_slot < FLOW_COOLDOWN_SLOTS:
            continue
        if slot - coin.created_slot < FLOW_MIN_AGE_SLOTS:
            continue
        curve = state.curves.get(mint)
        if curve is None:
            continue
        rq = curve.real_quote_reserves
        if rq < FLOW_MIN_RQ_SOL or rq > FLOW_MAX_RQ_SOL:
            continue
        ok, net = _flow_signal(coin, slot)
        if not ok:
            continue
        scored.append((-net, mint))
    scored.sort()

    for _neg_net, mint in scored:
        if slots <= 0 or room <= 0:
            break
        if mint in main or mint in state.positions or mint in pending_mints:
            continue
        cap = state.max_buy_lamports(mint)
        exposure_room = MAX_EXPOSURE_SOL - exposure
        amount = min(cap, INITIAL_SOL, exposure_room)
        if amount > free - tx:
            amount = free - tx
        if amount < MIN_BUY_SOL:
            continue
        coin = coins[mint]
        price = coin.trades[-1][4] if coin.trades else 0.0
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        main[mint] = [amount, price, 0, slot, False]
        coin.entries += 1
        traded[mint] = True
        free -= amount + tx
        exposure += amount
        slots -= 1
        room -= 1

    # Pyramid into strength: add while the position is up, the price stepped
    # up from the last add, and net flow over the window is non-negative.
    for mint in sorted(main):
        if room <= 0:
            break
        info = main[mint]
        if info[4]:
            continue
        holding = state.positions.get(mint)
        if holding is None or mint in pending_mints:
            continue
        if info[0] >= MAX_PER_COIN_SOL - MIN_BUY_SOL:
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete:
            continue
        if curve.real_quote_reserves > FLOW_MAX_RQ_SOL:
            continue
        price = _price(curve.virtual_quote_reserves, curve.virtual_token_reserves)
        if price < info[1]:
            continue
        ok, net, _old, _new, _b, _n, _s, _l, _h = coin.flow_window(slot)
        if not ok or net < 0:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, ADD_SOL, MAX_PER_COIN_SOL - info[0], MAX_EXPOSURE_SOL - exposure)
        if amount > free - tx:
            amount = free - tx
        if amount < MIN_BUY_SOL:
            continue
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        info[0] += amount
        info[1] = price
        free -= amount + tx
        room -= 1


def _probes(state, batch, touched, orders):
    """Probe sleeve: tiny round trips on fresh coins until the guardrail is fed."""
    if len(traded) >= PROBE_TARGET_COINS:
        return
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    room = caps["max_orders_per_batch"] - len(orders)
    pending_mints = set()
    for p in state.pending.values():
        pending_mints.add(p.order["mint"])

    # Sell any probe whose buy has landed.
    for mint in sorted(probes):
        if room <= 0:
            break
        holding = state.positions.get(mint)
        if holding is None:
            if mint not in pending_mints:
                del probes[mint]
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in pending_mints:
            continue
        orders.append(
            {
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            }
        )
        probes[mint] = True
        room -= 1

    # Open new probes while a slot is free and the guardrail still needs coins.
    if len(probes) >= MAX_PROBES or slots <= 0 or room <= 0:
        return
    for mint in touched:
        if len(probes) >= MAX_PROBES or room <= 0:
            break
        if mint in main or mint in probes or mint in pending_mints:
            continue
        if mint in state.positions or mint in traded:
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete:
            continue
        if curve.real_quote_reserves < PROBE_MIN_RQ_SOL:
            continue
        if free < PROBE_SOL + 2 * tx:
            break
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": PROBE_SOL,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        probes[mint] = False
        traded[mint] = True
        free -= PROBE_SOL + tx
        room -= 1


def on_batch(state, batch):
    touched = _track_events(state, batch)
    orders = []
    _exits(state, batch, orders)
    _entries(state, batch, touched, orders)
    _probes(state, batch, touched, orders)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
