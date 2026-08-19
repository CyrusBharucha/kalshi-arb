# Kalshi Arbitrage Engine

A real-time engine that streams Kalshi order books, tests every market against five no-arbitrage
rules, and throws out any candidate that does not survive taker fees and real order-book depth.

**[Open the live dashboard →](https://kalshi-arb-tva5pkwy8zavn4qjcwrg9c.streamlit.app/)**

> [!IMPORTANT]
> **Result: Kalshi is efficiently priced.** Across 6,000+ open events (14,000+ markets), no
> candidate cleared the bar for an exploitable trade: at least 2¢ per contract after fees, with real
> depth behind every leg. Single-contract arbitrage is ruled out by how the order book works, and
> almost every multi-outcome "arb" is an event whose listed outcomes don't cover every possibility.
> The one genuine gap observed was 4.5¢ across five legs, and fees took all but a fraction of a cent
> of it. The full analysis is in **[FINDINGS.md](data/FINDINGS.md)**.

This is a detection and research tool. It never places orders.

---

## Contents

- [Why this is interesting](#why-this-is-interesting)
- [How it works](#how-it-works)
- [The five scanners](#the-five-scanners)
- [The false-positive filter](#the-false-positive-filter)
- [Cross-asset implied probabilities](#cross-asset-implied-probabilities)
- [Dashboard](#dashboard)
- [Results](#results)
- [Stack](#stack)

---

## Why this is interesting

Kalshi is a CFTC-regulated US exchange for event contracts. Each contract pays **$1.00 if YES** and
**$0 if NO**, so prices behave like probabilities, and related contracts have to obey simple
identities. Every outcome of an event that must have exactly one winner should cost $1.00 in total,
and "above $70" must always be at least as likely as "above $75". When executable prices break one
of those identities by more than the cost of trading, buying the right legs locks in a profit no
matter how the event resolves.

Finding apparent violations is easy. Almost all of them are fake: a stale quote, a book with one
contract on it, a delta that arrived on one side before the other, or an event whose listed
outcomes don't actually cover every possibility. Most of the engineering here is the validation
layer that separates a real opportunity from a bad quote, plus a fee model that decides whether a
real one is worth anything.

---

## How it works

```mermaid
flowchart LR
    A["Synthesis WebSocket<br/>Kalshi L2 order books"] --> B["Local book cache<br/>gap + staleness tracking"]
    K["Kalshi public REST API<br/>events, market counts, prices"] --> C
    B --> C["Scanner thread<br/>CE · ME · Threshold"]
    C --> D["False-positive filter<br/>fees · depth · structure · dedup"]
    D --> E[("Neon Postgres<br/>SQLite fallback")]
    E --> F["Streamlit dashboard"]
    Y["Yahoo Finance<br/>oil, FX, T-bills"] --> G["Cross-asset model"]
    G --> F
    H["GitHub Actions<br/>scheduled REST scans"] --> I["data/*.jsonl<br/>committed scan logs"]
    I --> F
```

1. **Feed.** A background thread holds a WebSocket to Synthesis, which relays Kalshi's level-2
   order books. Each book records when it was last updated and whether a sequence gap was detected,
   so the scanner can skip anything stale.
2. **Scan.** Live books are grouped by event and checked against each no-arbitrage rule.
3. **Filter.** A candidate has to pass every gate in the [false-positive filter](#the-false-positive-filter)
   before it's stored.
4. **Store.** Survivors go to Neon Postgres, with a local SQLite fallback when the database is
   unreachable.
5. **Present.** The Streamlit dashboard reads the store, the live feed's health, and the committed
   research logs.

Two GitHub Actions jobs also run the scanners on a schedule against the public Kalshi REST API and
commit their status to `data/`, so there is a record even when the dashboard is asleep.

---

## The five scanners

Each scanner checks one identity that has to hold if prices are consistent.

| Scanner | Holds when prices are consistent | Trade if it's violated | Runs in |
|---|---|---|---|
| **Complement** (YES/NO) | YES ask + NO ask ≥ $1.00 on one contract | Buy YES and NO on the same contract | Hourly Synthesis job, `engine/yes_no.py` |
| **Collectively exhaustive** (CE) | Σ YES asks ≥ $1.00 when exactly one outcome must win | Buy YES on every outcome | Live L2 scanner, REST scan |
| **Mutually exclusive** (ME) | Σ NO asks ≥ (N − 1) × $1.00 when at most one of N outcomes can win | Buy NO on every outcome | Live L2 scanner, REST scan |
| **Threshold ladder** | P(X > k₁) ≥ P(X > k₂) whenever k₁ < k₂ | Buy YES on the lower strike, NO on the higher | Live L2 scanner, REST scan |
| **Superset / subset** | P(A) ≥ P(B) whenever B implies A | Buy YES on the superset, NO on the subset | `engine/relationship_detector.py`, `engine/nested_contracts.py` |

The complement check is disabled in the live loop. Kalshi derives each side's ask from the other
side's bid, so YES ask + NO ask can't fall below $1.00 on a resting book; every live hit was a feed
artifact. [FINDINGS.md](FINDINGS.md#1-complement-arbitrage-is-structurally-impossible) explains why.

---

## The false-positive filter

A candidate is only stored if it clears every gate below. The gates run cheapest first, so the
expensive REST checks only see candidates that already look real.

| Gate | What it rejects |
|---|---|
| **Taker fees** | Net edge after Kalshi's taker fee on *every* leg must be at least **2¢**. |
| **L2 depth** | At least **2 contracts** must be resting at the quoted price on every leg. A price with nothing behind it isn't executable. |
| **Freshness** | Legs whose book hasn't updated in 5 minutes, or whose feed reported a sequence gap, are skipped. |
| **Sanity bounds** | Gross edges too large to be real (over 10¢, or 25¢ for CE), which point to a stale or crossed book. Threshold legs priced under 5¢, and events where most legs sit at the 1¢ minimum tick. |
| **Exhaustiveness** | For CE, the listed outcomes must provably cover every possibility: a contiguous numeric range with both ends closed, or a genuine catch-all ("No other person"). Each series is classified by market type, and unknown series are blocked by default. Title patterns such as "Who will…", award nominees, and "before <date>" deadlines are rejected. |
| **Leg count** (CE) | The number of legs seen on the feed must match the number of markets Kalshi lists for the event. If the count can't be fetched, the candidate is dropped. |
| **REST re-verify** (CE) | Prices are re-checked against Kalshi's REST API before the candidate is written. |
| **Dedup** | The same opportunity isn't stored again within 5 minutes. |

Every gate keeps a counter, and the **Live arbitrage** page shows how many candidates each one
stopped, per strategy.

### Fee model

Kalshi charges a taker fee on every fill:

```
fee = 0.07 × C × P × (1 − P)        C = contracts, P = price in dollars
```

That peaks at 1.75¢ per contract at a 50¢ price. It sounds small, but it applies to every leg, so
buying all five outcomes of an event costs about 4 to 9¢ per set. That's about as large as the
biggest real gap the scanners found.

The engine ([`engine/fees.py`](engine/fees.py)) rounds the fee **up to a whole cent per contract**,
which is deliberately conservative: a 2.5¢ leg is charged 1¢ instead of about 0.17¢. Kalshi only
rounds the total to the cent, and credits the rounding back across fills
([fee rounding](https://docs.kalshi.com/getting_started/fee_rounding)). Combined with the 2¢
minimum net edge, the scanner only reports trades that stay profitable after slippage. Every scanner
and script calls this one function.

---

## Cross-asset implied probabilities

Kalshi lists strike ladders on prices that also trade in traditional markets. The cross-asset layer
([`dashboard/cross_asset.py`](dashboard/cross_asset.py)) converts the traditional market's price
into a model probability for each Kalshi contract and compares it with the Kalshi price.

| Asset | Kalshi series | Reference (Yahoo Finance) | Model |
|---|---|---|---|
| WTI crude oil | `KXWTI`, `KXWTIW` | `CL=F` | Lognormal, 30-day realised volatility |
| USD/CAD | `KXUSDCADAW` | `USDCAD=X` | Lognormal |
| EUR/USD | `KXEURUSDAW` | `EURUSD=X` | Lognormal |
| USD/JPY | `KXUSDJPY` | `JPY=X` | Lognormal |
| Fed funds target | `KXFED` | `^IRX` (13-week T-bill) | Normal, ±25 bp per FOMC meeting to expiry, scaled by √meetings |

A contract is flagged only when the model probability beats the Kalshi ask (or bid) by more than the
taker fee. The page plots the model's probability curve against the Kalshi ladder, and accepts
a manual reference price when Yahoo is unreachable.

These are model-relative signals, not arbitrage: they depend on the volatility assumption and can
be wrong.

---

## Dashboard

**[Open the live dashboard](https://kalshi-arb-tva5pkwy8zavn4qjcwrg9c.streamlit.app/)**

| Page | What it shows |
|---|---|
| **Overview** | Scanner status, detection funnel, and fee waterfall for the closest call. |
| **Live Arbitrage** | Candidates from the live scanner, filter gate counts per strategy, and per-leg price and fee breakdown. |
| **Findings** | Key research results: events scanned, exploitable candidates found, and why Kalshi is efficiently priced. |
| **Cross-Asset** | Kalshi strike ladders priced off oil, FX and rates, with fee-adjusted signals. |
| **Canadian Markets** | Bank of Canada rate decision contracts and implied probabilities. |

---

## Results

The headline numbers come from the research scan logged in [`data/`](data) and the stored
detections. See **[FINDINGS.md](data/FINDINGS.md)** for the method, evidence and caveats.

| | |
|---|---|
| Events scanned per full pass | **6,000** (14,000+ markets) |
| Full passes logged | **813**, median 14 s each |
| Multi-outcome (mutually exclusive) events | **5,597** |
| Verified exhaustive events (safe to price as CE) | **11** |
| Events with a positive gross edge | **1** (`KXNEXTSTATE-29`) |
| Events with a positive edge **after fees** | **0** |
| Best gross edge observed | **4.5¢** on 5 legs: **−1.5¢** net with the engine's rounded fees (6.0¢), **+0.3¢** with Kalshi's exact fee (4.2¢) |
| Exploitable candidates (≥ 2¢ net, ≥ 2 contracts deep) | **0** |

Why there's nothing to trade:

1. **The order book rules out complement arbs.** YES ask = $1 − best NO bid, and NO ask = $1 −
   best YES bid, so the two asks can't sum to less than $1.
2. **Most multi-outcome "arbs" are illusions.** The outcomes listed for "Next Pope" or "51st state"
   don't cover every possibility, so buying all of them doesn't guarantee a payout.
3. **Fees absorb the real gaps.** On the 11 events where buying every outcome *is* guaranteed to
   pay $1, the only gap ever seen left at most 0.3¢ per contract after Kalshi's exact fee. On the
   50 contracts available that's about 14¢ in total, before any slippage across five separate
   orders.
4. **Market makers keep ladders consistent.** No threshold or mutually exclusive candidate survived
   fees and the depth check.

---

## Stack

| Layer | Technology |
|---|---|
| Language | Python 3.11 |
| Live data | [Synthesis](https://synthesis.trade) WebSocket relay of Kalshi level-2 order books |
| Reference data | Kalshi public REST API (`api.elections.kalshi.com`), Yahoo Finance via `yfinance` |
| Storage | Neon serverless PostgreSQL; SQLite fallback for local runs |
| Analytics | pandas, NumPy, SciPy; SQL views and indexes in `database/sql/` |
| Dashboard | Streamlit (`st.navigation`, `st.fragment`), Plotly |
| Automation | GitHub Actions: test suite on every push, scheduled REST scans |
| Tests | pytest, including Streamlit `AppTest` runs of every dashboard page |

---

Built by Cyrus Bharucha.
