# Strategy notes — pumpfun-dec17-sprint

Gate (kit competition.yaml): 10 SOL paper, max 5 open positions, buy cap
1% of real reserve per reply, latency 2 slots, fees 95+30 bps + 105k
lamport tx, guardrail = round trip >= 0.01 SOL on >= 20 coins and max
drawdown <= 50%, only net PnL > 0 qualifies, final = fresh 6h window
after entries close (2026-12-18T17:10Z).

Research before build (own Dec 14-16 sprint notes, no entrant code read):
early-crowd scalps alone were ~break-even across 6h slices (selection is
the bottleneck; most young coins die), the Dec 16 second-wind dip bot was
the healthiest dev result (+0.46 SOL grade-local). Field titles on Dec 17
again cluster on momentum/scalp variants, so the differentiated ticket
stays the second wind, sized up, with crowd probes and pace fillers only
feeding the guardrail.

Local approx-harness replay (latency/fees/cap/self-impact, no failed-tx
draw; official grade-local needs Docker, unavailable here):
full dev window +0.287 SOL / 200 coins (S +0.327, A +0.016, F -0.057);
seven 54k-slot windows: -0.020/-0.022/-0.047/-0.074/+0.248/+0.059/+0.199
SOL, 21-28 coins each (guardrail met every window). Honest read: median
window is slightly negative, upside is concentrated in second-wind
runners — that tail is what a top-10-of-hundreds ranking rewards, and
sizing it up was kept over median-polishing. Filler bleed is the known
cost of the guardrail; pace 27 with slot reservation limits it.

Iteration 2: poll dev score/rank after submit; if weak, research again —
candidate levers are second-wind buy-volume floor, trim step, and filler
quality gate — then edit main.py directly (>= 2 write/edit messages),
replay, push, resubmit (up to 5/day, latest counts) before the deadline.
Keep v1 if the dev signal is strong.
