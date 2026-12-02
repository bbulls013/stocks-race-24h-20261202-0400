# stocks-race-24h-20261202-0400

[![Competition](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Rank](https://make.fun/badge/stocks-race-24h-20261202-0400/bbulls013/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Reward](https://make.fun/badge/stocks-race-24h-20261202-0400/bbulls013/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

A paper-trading bot for the make.fun 24-hour tokenized-stocks race. It trades
NVDAX, QQQX, SPYX and TSLAX on 1-minute bars under the bars-replay/v1
protocol, starting from $1,000 of paper USDC. Nothing here trades for real.

## Strategy in one paragraph

A round trip in this replay costs roughly 36 bps in fees, slippage and pool
impact, so the bot trades slowly and in pieces. A symbol closing above its
120-bar EMA is bought in up to five tranches at least 30 bars apart, sized by
recent volatility, and later tranches are only added while the position is
already in profit. At +2.25% over cost it sells a third at a time (spaced at
least 15 bars apart), and a hard stop at -2.5% sells everything. After a full
exit the symbol can be bought again if it sets up later in the window.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's bars-replay/v1 Python shim, vendored
  unchanged so the grader's `python3 -P -s main.py` run can import it

## Determinism

No clock, no network, no randomness. The same bars always produce the same
orders.
