"""Second-wind dip re-ignition bot for the make.fun pump.fun 6h paper sprint.

Protocol: agent-fun/replay/v2. Each hello/batch message carries events; the
bot answers every batch with orders for that slot. Deterministic: no clock,
no network, no random draws -- only the batch stream decides.

Research basis (own prior sprints, Dec 14-16): early-crowd scalps alone were
roughly break-even across 6h slices (selection is the bottleneck, most young
coins die), while buying a proven coin's second wind -- a deep pullback from
a real peak, then fresh broad buy flow re-igniting it -- was the healthiest
dev result so far. So the second wind is the primary, larger ticket; small
early-crowd probes and pace fillers only keep the 20-coin guardrail fed.

Tiers
  S  second wind: virtual quote reserves once reached >= 36 SOL (the coin
     proved demand), price now 28-62% below its peak, rebounding >= +9%
     off the last-75-slot low, >= 8 distinct buyers and >= 50% buy share
     of volume over the last 150 slots, creator has never sold. Stake up
     to 0.45 SOL, bounded by 95% of the 1%-of-real-reserve size cap.
     Pre-existing coins need 900 slots of observation first, so a peak
     truncated by the window opening cannot fake a pullback.
  A  early crowd: age <= 40 slots, >= 6 buyers, zero sells, real reserves
     1.5-25 SOL, price <= 1.3x launch, creator bought <= 1.5 SOL and never
     sold, top buyer <= 45% of buy volume. Stake <= 0.04 SOL.
  F  pace filler: only when filled+pending coins fall behind a 27-coins-
     per-54k-slots pace (guardrail is 20 round trips >= 0.01 SOL). Young
     coin with >= 4 buyers, minimum-size ticket.

Exits are mechanical per tier: stop-loss, take-profit or trailing stop
after a run, 40% trims at each +60% step on tier S, creator-sell exit,
stale and max-hold time stops. A coin is bought at most once, ever.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = 1_000_000_000
LAUNCH_PRICE = 30.0 * SOL / 1_073_000_000_000_000  # virtual quote / virtual token at create
FEE_KEEP = 0.9875  # 95 + 30 bps protocol+creator fees, kept fraction on a sell

# tier -> (stop, take_profit, trail_after, trail_gap, stale_slots, stale_min_gain, max_hold)
EXITS = {
    "S": (-0.09, 9.99, 0.15, 0.10, 300, 0.03, 1500),
    "A": (-0.06, 0.30, 0.20, 0.08, 40, 0.02, 250),
    "F": (-0.06, 0.18, 0.12, 0.06, 60, 0.01, 300),
}
PACE_COINS = 27          # target coins per 54k slots (guardrail: 20)
PACE_SLOTS = 54_000
BUY_SLIPPAGE_BPS = 2000
SELL_SLIPPAGE_BPS = 10_000


class Coin:
    __slots__ = ("creator", "born", "created", "creator_buy", "creator_sold",
                 "buyers", "buy_vol", "top_buy", "sells", "peak_price",
                 "recent", "prices")

    def __init__(self, creator, born, created=True):
        self.creator = creator
        self.born = born        # create slot, or first-seen slot if pre-existing
        self.created = created  # False: coin already existed when window opened
        self.creator_buy = 0
        self.creator_sold = False
        self.buyers = set()
        self.buy_vol = 0
        self.top_buy = {}      # user -> lamports bought (early phase only matters)
        self.sells = 0
        self.peak_price = 0.0
        self.recent = deque()  # (slot, user, sol_lamports, is_buy), last ~200 slots
        self.prices = deque()  # (slot, price), last ~200 slots


class Bot:
    def __init__(self):
        self.coins = {}        # mint -> Coin
        self.meta = {}         # mint -> [tier, entry_slot, peak_gain, trims_done]
        self.bought = set()    # every mint ever ordered (never rebuy)
        self.filled = set()    # mints with a filled buy (guardrail pace)
        self.sell_pending = set()
        self.first_slot = None

    # -- stream bookkeeping -------------------------------------------------
    def observe(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        for fill in batch["fills"]:
            mint = fill["mint"]
            if fill["side"] == "buy" and fill["status"] == "filled":
                self.filled.add(mint)
            elif fill["side"] == "buy" and fill["status"] == "rejected":
                self.meta.pop(mint, None)  # slot freed; coin stays never-rebuy
            elif fill["side"] == "sell":
                self.sell_pending.discard(mint)
        touched = []
        for e in batch["events"]:
            mint = e["mint"]
            kind = e["event"]
            if kind == "CreateEvent":
                self.coins[mint] = Coin(e.get("creator"), e["slot"])
                continue
            if kind != "TradeEvent":
                continue
            coin = self.coins.get(mint)
            if coin is None:
                coin = self.coins[mint] = Coin(e.get("creator"), e["slot"], created=False)
            sol = int(e.get("sol_amount") or e.get("quote_amount") or 0)
            user = e.get("user")
            is_buy = bool(e["is_buy"])
            if is_buy:
                coin.buyers.add(user)
                coin.buy_vol += sol
                coin.top_buy[user] = coin.top_buy.get(user, 0) + sol
                if user == coin.creator:
                    coin.creator_buy += sol
            else:
                coin.sells += 1
                if user == coin.creator:
                    coin.creator_sold = True
            coin.recent.append((e["slot"], user, sol, is_buy))
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            if vt > 0:
                price = vq / vt
                if price > coin.peak_price:
                    coin.peak_price = price
                coin.prices.append((e["slot"], price))
            while coin.recent and coin.recent[0][0] < slot - 200:
                coin.recent.popleft()
            while coin.prices and coin.prices[0][0] < slot - 200:
                coin.prices.popleft()
            touched.append(mint)
        return touched

    # -- entry gates ---------------------------------------------------------
    def second_wind(self, state, mint, coin, curve, slot):
        # Pre-existing coins qualify too, but only after a long observation:
        # a truncated peak history fakes a pullback that never happened.
        if coin.creator_sold or slot - coin.born < (120 if coin.created else 900):
            return 0
        if curve.virtual_quote_reserves < 36 * SOL or coin.peak_price <= 0:
            return 0
        price = curve.virtual_quote_reserves / max(curve.virtual_token_reserves, 1)
        pullback = 1.0 - price / coin.peak_price
        if not 0.28 <= pullback <= 0.62:
            return 0
        low75 = min((p for s, p in coin.prices if s >= slot - 75), default=price)
        if price < low75 * 1.09:  # re-ignition, not still falling
            return 0
        buyers, buy_vol, sell_vol = set(), 0, 0
        for s, user, sol, is_buy in coin.recent:
            if s < slot - 150:
                continue
            if is_buy:
                buyers.add(user)
                buy_vol += sol
            else:
                sell_vol += sol
        if len(buyers) < 8 or buy_vol < 2 * SOL:
            return 0
        if buy_vol < sell_vol:  # buy share of recent volume at least half
            return 0
        cap = state.max_buy_lamports(mint) * 95 // 100
        stake = min(cap, 450_000_000)
        return stake if stake >= 80_000_000 else 0

    def early_crowd(self, state, mint, coin, curve, slot):
        if not coin.created or slot - coin.born > 40 or coin.sells:
            return 0
        if coin.creator_sold or coin.creator_buy > 1_500_000_000:
            return 0
        if len(coin.buyers) < 6:
            return 0
        real = curve.real_quote_reserves
        if not 1_500_000_000 <= real <= 25 * SOL:
            return 0
        price = curve.virtual_quote_reserves / max(curve.virtual_token_reserves, 1)
        if price > LAUNCH_PRICE * 1.3:
            return 0
        if coin.buy_vol and max(coin.top_buy.values(), default=0) > coin.buy_vol * 0.45:
            return 0
        cap = state.max_buy_lamports(mint) * 95 // 100
        stake = min(cap, 40_000_000)
        return stake if stake >= 11_000_000 else 0

    def pace_filler(self, state, mint, coin, curve, slot):
        if not coin.created or slot - coin.born > 200 or coin.creator_sold:
            return 0
        if len(coin.buyers) < 6 or coin.sells > 2:
            return 0
        if curve.real_quote_reserves < 2_000_000_000:
            return 0
        cap = state.max_buy_lamports(mint) * 95 // 100
        return 12_000_000 if cap >= 12_000_000 else 0

    def behind_pace(self, state, slot):
        elapsed = max(slot - (self.first_slot or slot), 0)
        want = PACE_COINS * elapsed / PACE_SLOTS
        have = len(self.filled) + sum(
            1 for p in state.pending.values() if p.order["side"] == "buy")
        return have < want - 1

    # -- exits ---------------------------------------------------------------
    def exit_orders(self, state, slot, budget):
        orders = []
        for mint in sorted(state.positions):
            if len(orders) >= budget or mint in self.sell_pending:
                continue
            holding = state.positions[mint]
            curve = state.curves.get(mint)
            meta = self.meta.get(mint)
            if curve is None or curve.complete or holding.cost_lamports <= 0:
                continue
            tier, entry_slot, peak_gain, trims = meta or ("F", slot, 0.0, 0)
            price = curve.virtual_quote_reserves / max(curve.virtual_token_reserves, 1)
            value = holding.token_amount * price * FEE_KEEP
            gain = value / holding.cost_lamports - 1.0
            if gain > peak_gain:
                peak_gain = gain
                if meta:
                    meta[2] = gain
            stop, take, trail_after, trail_gap, stale, stale_gain, max_hold = EXITS[tier]
            coin = self.coins.get(mint)
            held = slot - entry_slot
            sell_frac = 0.0
            if coin is not None and coin.creator_sold:
                sell_frac = 1.0
            elif gain <= stop or gain >= take:
                sell_frac = 1.0
            elif peak_gain >= trail_after and gain <= peak_gain - trail_gap:
                sell_frac = 1.0
            elif tier == "S" and gain >= 0.60 * (trims + 1):
                sell_frac = 0.40  # bank part of a runner, let the rest ride
                if meta:
                    meta[3] = trims + 1
            elif held >= stale and gain < stale_gain:
                sell_frac = 1.0
            elif held >= max_hold:
                sell_frac = 1.0
            if sell_frac:
                amount = int(holding.token_amount * sell_frac)
                if amount > 0:
                    orders.append({"side": "sell", "mint": mint,
                                   "token_amount": amount,
                                   "max_slippage_bps": SELL_SLIPPAGE_BPS})
                    self.sell_pending.add(mint)
        return orders

    # -- one batch -------------------------------------------------------------
    def on_batch(self, state, batch):
        slot = batch["slot"]
        touched = self.observe(batch)
        caps = state.hello["caps"]
        budget = caps["max_orders_per_batch"]
        orders = self.exit_orders(state, slot, budget)

        slots_free = caps["max_open_positions"] - state.committed_position_count()
        free = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        behind = self.behind_pace(state, slot)

        # Score touched coins: second winds first, then crowd, then filler.
        candidates = []
        seen = set()
        for mint in touched:
            if mint in seen or mint in self.bought or mint in state.positions:
                continue
            seen.add(mint)
            coin = self.coins.get(mint)
            curve = state.curves.get(mint)
            if coin is None or curve is None or curve.complete:
                continue
            stake = self.second_wind(state, mint, coin, curve, slot)
            if stake:
                candidates.append((0, -stake, mint, "S", stake))
                continue
            stake = self.early_crowd(state, mint, coin, curve, slot)
            if stake:
                candidates.append((1, -stake, mint, "A", stake))
                continue
            if behind and slots_free >= 3:  # never let fillers block a second wind
                stake = self.pace_filler(state, mint, coin, curve, slot)
                if stake:
                    candidates.append((2, -stake, mint, "F", stake))

        for _rank, _neg, mint, tier, stake in sorted(candidates):
            if len(orders) >= budget or slots_free <= 0:
                break
            if free < stake + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            self.bought.add(mint)
            self.meta[mint] = [tier, slot, 0.0, 0]
            free -= stake + tx
            slots_free -= 1
        return orders


_bot = Bot()


def on_batch(state, batch):
    return _bot.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)

