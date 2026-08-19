# Research findings: is there arbitrage on Kalshi?

**Short answer: no, not in any form worth trading.** Across 6,000+ open events (14,000+ markets),
the engine found no candidate that cleared its bar for an exploitable trade: at least 2¢ per
contract after taker fees, with at least 2 contracts resting at the quoted price on every leg.

Four things explain this, and each is backed by the evidence below:

1. **Complement arbitrage can't exist on a resting book.** Kalshi derives each side's ask from the
   other side's bid, so YES ask + NO ask is always above $1.00.
2. **Almost every multi-outcome "arb" is an illusion.** The listed outcomes don't cover every
   possibility, so buying all of them doesn't guarantee a $1 payout.
3. **On the events where it *is* guaranteed, the gaps are smaller than the fees.** Only 11 events
   passed a strict exhaustiveness test. Only one of them was ever priced below $1, and the best gap
   seen (4.5¢ across five legs) left at most 0.3¢ per contract after fees.
4. **Market makers keep strike ladders and exclusive sets consistent.** No threshold or mutually
   exclusive candidate survived fees and the depth check.

---

## Contents

- [Method](#method)
- [Results at a glance](#results-at-a-glance)
- [1. Complement arbitrage is structurally impossible](#1-complement-arbitrage-is-structurally-impossible)
- [2. Most cross-market arbs are non-exhaustive events](#2-most-cross-market-arbs-are-non-exhaustive-events)
- [3. The closest call: KXNEXTSTATE-29](#3-the-closest-call-kxnextstate-29)
- [4. Exhaustive events are overpriced, not underpriced](#4-exhaustive-events-are-overpriced-not-underpriced)
- [5. Why fees decide the outcome](#5-why-fees-decide-the-outcome)
- [Exhaustiveness classification](#exhaustiveness-classification)
- [Order book API notes](#order-book-api-notes)
- [Data files](#data-files)
- [Caveats](#caveats)
- [Conclusion](#conclusion)

---

## Method

Two scanners produced the evidence here.

**Live L2 scanner** ([`dashboard/ws_bridge.py`](dashboard/ws_bridge.py)). It streams Kalshi
level-2 order books over the Synthesis WebSocket and checks collectively exhaustive, mutually
exclusive and threshold relationships on every scan cycle. Candidates must pass the full
[false-positive filter](../README.md#the-false-positive-filter) (fees, depth, freshness, structure and
dedup) before they're stored.

**Research scan** ([`scripts/autonomous_arb_loop.py`](scripts/autonomous_arb_loop.py)). On each
pass it pages through Kalshi's public `/events` listing (200 events per page, up to 30 pages), keeps
the mutually exclusive events with at least two active markets, and applies a strict exhaustiveness
test. For every event that passes, it prices the cost of buying YES on every outcome and records
the gross edge, fees and net edge. It ran continuously on 1 November 2026, from 08:32 to 15:56 UTC:
**813 passes**, one every 30 seconds, with a median of 14 seconds per pass.

Fees are computed with [`engine/fees.py`](engine/fees.py), which rounds Kalshi's taker fee up to a
whole cent per contract. [Section 5](#5-why-fees-decide-the-outcome) also gives the exact fee.

---

## Results at a glance

From [`data/scan_summary.jsonl`](data/scan_summary.jsonl) and
[`data/price_snapshots.jsonl`](data/price_snapshots.jsonl):

| Stage | Events |
|---|---:|
| Open events scanned per pass | 6,000 |
| Mutually exclusive, with 2+ active markets | 5,597 |
| Strictly exhaustive (safe to price as "buy every outcome") | 11 |
| Ever priced below $1.00 (positive gross edge) | 1 |
| Positive net edge with the engine's fee model | 0 |
| Net edge ≥ 2¢ per contract (exploitable) | 0 |

The 11 exhaustive events were nine annual GDP-growth ladders (`KXGDPYEAR-28` to `-36`) and two
cabinet-pick events with a genuine "No other person" outcome (`KXNEXTSTATE-29`, `KXNEXTDEF-29`).

The detection stores ([`dashboard/live_arbs.db`](dashboard/live_arbs.db) and
[`dashboard/dashboard.db`](dashboard/dashboard.db)) cover 30 October to 2 November 2026. Every stored
record is `KXNEXTSTATE-29`, and every one is negative after fees. No complement, mutually exclusive
or threshold candidate reached the store.

---

## 1. Complement arbitrage is structurally impossible

**The trade:** buy YES and NO on the same contract for less than $1.00 total. Exactly one side
pays $1.00, so the difference is profit.

**Why it can't happen:** Kalshi's order book holds only *bids*. A YES bid at 40¢ is the same order
as a NO offer at 60¢, so asks are derived from the opposite side's bids:

```
best YES ask = $1.00 − best NO bid
best NO ask  = $1.00 − best YES bid

YES ask + NO ask = $2.00 − (best YES bid + best NO bid)
```

If the best YES bid and best NO bid added up to $1.00 or more, they would be two opposite orders
willing to trade with each other, and the matching engine would fill them at once. So on a resting
book the two bids always sum to less than $1.00, and the two asks always sum to *more* than $1.00.
A complement arb would need a crossed book, which the matching engine doesn't allow.

**What we saw:** a manual check of more than 2,000 order books found none crossed. The live feed
did produce apparent complement arbs, but they were artifacts: Synthesis sends book deltas one side
at a time, so for a few hundred milliseconds a book can look crossed when it isn't. The complement
scanner was taken out of the live loop for this reason, and the structural gates (5¢ price floor,
10¢ gross cap, book freshness) catch any that slip through elsewhere.

---

## 2. Most cross-market arbs are non-exhaustive events

**The trade (collectively exhaustive, CE):** if exactly one outcome of an event must win, buying YES
on every outcome pays exactly $1.00. If the total cost is below $1.00 after fees, the difference is
profit.

**The catch:** that only holds if the listed outcomes cover *every* possibility. Kalshi flags many
events as mutually exclusive, meaning at most one outcome can win, but most don't list every
possible winner. If the real winner isn't listed, every YES leg loses.

Before the exhaustiveness classifier existed, an exploratory scan of about 5,600 mutually exclusive
events turned up 13 apparent CE arbs. All 13 were on non-exhaustive events. The largest:

| Event | Apparent edge | Why it isn't an arb |
|---|---:|---|
| 51st US state | +77.7¢ | 8 possibilities listed, with no catch-all |
| Next Pope | +55.7¢ | 7 cardinals listed, out of many who could be chosen |
| Goldman Sachs COO | +27.0¢ | 5 candidates listed, out of many possible appointees |
| 2028 presidential matchup | +12.8¢ | 16 matchups listed, out of many possible pairings |
| Putin–Zelenskyy meeting location | +9.0¢ | 9 locations listed, with no catch-all |
| Trump AG count | +1.8¢ | Covered outcomes 2 to 5, with no "1 or fewer" or "6 or more" market |

The last one initially looked valid because its outcomes formed a contiguous range. It failed
because the range wasn't closed at either end. That case is why the classifier now requires both
an upper and a lower bound ([see below](#exhaustiveness-classification)).

The bigger the apparent edge, the more obviously the outcome list was incomplete: the market prices
in the probability of an unlisted winner. These events were logged during exploratory runs and
aren't in the committed data files.

---

## 3. The closest call: KXNEXTSTATE-29

*"Who will be Trump's next Secretary of State?"* is genuinely exhaustive because one of its five
outcomes is "No other person". It was the only exhaustive event ever priced below $1.00.

**Best snapshot** (30 October and 2 November 2026, with 50 contracts available on every leg):

| Outcome | YES ask | Fee (engine) | Fee (exact) |
|---|---:|---:|---:|
| No other person | 55.0¢ | 2¢ | 1.73¢ |
| Robert O'Brien | 15.0¢ | 1¢ | 0.89¢ |
| Ric Grenell | 14.0¢ | 1¢ | 0.84¢ |
| Bill Hagerty | 9.0¢ | 1¢ | 0.57¢ |
| Mike Waltz | 2.5¢ | 1¢ | 0.17¢ |
| **Total** | **95.5¢** | **6.0¢** | **4.21¢** |

| | Engine fee model | Exact fee |
|---|---:|---:|
| Gross edge ($1.00 − 95.5¢) | +4.5¢ | +4.5¢ |
| Fees | −6.0¢ | −4.2¢ |
| **Net edge per set** | **−1.5¢** | **+0.3¢** |

**During the 1 November research scan** the Bill Hagerty and Ric Grenell asks were 1¢ higher, which
put the total at 97.5¢ for 425 of the 799 passes that priced the event: +2.5¢ gross, −3.5¢ net with
the engine's fees, and −1.8¢ with the exact fee. For the other 374 passes it was 98.5¢.

So the single real pricing gap found in the study was worth, at best, **0.3¢ per contract, or about
14¢ on the 50 contracts available**. That's before any slippage. Capturing it would mean placing
five separate orders, with the risk that prices move between them. It's far below the 2¢ minimum
the engine requires before it calls a trade exploitable.

---

## 4. Exhaustive events are overpriced, not underpriced

The nine GDP-growth ladders are exhaustive by construction: contiguous ranges from a closed bottom
bucket to a closed top bucket. Buying YES on every bucket should cost about $1.00. In practice it
cost far more, and so did the next Secretary of Defense event:

| Event | Cheapest total YES ask seen | Best gross edge |
|---|---:|---:|
| `KXGDPYEAR-36` | $1.16 | −16¢ |
| `KXGDPYEAR-30` | $1.27 | −27¢ |
| `KXNEXTDEF-29` | $1.32 | −32¢ |
| `KXGDPYEAR-28` | $1.46 | −46¢ |

The other GDP-growth years fell between $1.30 and $1.39.

Each bucket's ask carries its own bid–ask spread, and thin far-dated buckets have wide spreads.
Summing the asks adds those spreads together, so "buy every outcome" costs well over $1.00. The
mirror trade, selling every outcome, means buying NO on each leg at its ask, which carries the same
spreads. Wide ladders are where market makers earn their spread, not where they leave money behind.

---

## 5. Why fees decide the outcome

Kalshi's taker fee is charged on every fill:

```
fee = 0.07 × C × P × (1 − P)        C = contracts, P = price in dollars
```

| Price | Exact fee per contract | Engine fee (rounded up to the cent) |
|---:|---:|---:|
| 2.5¢ | 0.17¢ | 1¢ |
| 10¢ | 0.63¢ | 1¢ |
| 25¢ | 1.31¢ | 2¢ |
| 50¢ | 1.75¢ | 2¢ |

The fee peaks at 50¢ and falls toward the extremes. It's charged on every leg, so the fee on a
multi-leg trade grows with the number of legs while the possible edge doesn't: a 5-leg set costs
about 4 to 9¢ in fees. Any gap smaller than that is not an arb.

The engine rounds up to a whole cent per contract. That overstates fees on cheap legs, which is
deliberate: a detector that reports trades that turn out to lose money is worse than one that is
slightly too strict. Kalshi only rounds the total to the cent, and credits the rounding back across
fills ([Kalshi fee rounding](https://docs.kalshi.com/getting_started/fee_rounding)). Using the exact
fee changes one result in this study: the closest call in [section 3](#3-the-closest-call-kxnextstate-29)
goes from −1.5¢ to +0.3¢. Nothing comes close to the 2¢ bar either way.

---

## Exhaustiveness classification

Every multi-outcome event is put into one of four tiers:

| Tier | Meaning | Example | Priced as CE? |
|---|---|---|---|
| **Validated** | Contiguous numeric ranges, closed at both ends | GDP growth "0% or below", 0–1%, …, "6% or above" | Yes |
| **Catch-all** | Has a genuine catch-all outcome ("Other", "No other person", "None of the above") | Next Secretary of State | Yes |
| **Partial** | Contiguous ranges, but open at one or both ends | Trump AG count, outcomes 2–5 only | No |
| **Unvalidated** | No evidence that the list is complete | Next Pope, 51st state | No |

Only validated and catch-all events can have real CE arbs. The live scanner applies the same idea
in more layers: series classified by market type (unknown series are blocked by default), title
patterns that signal a partial list ("Who will…", award nominees, "before <date>"), and a check that
the legs on the feed match the number of markets Kalshi lists for the event.

---

## Order book API notes

These details explain most of the early false positives.

- **Endpoint:** `GET /markets/{ticker}/orderbook` on `api.elections.kalshi.com/trade-api/v2`.
- **Response:** `orderbook_fp.yes_dollars` and `orderbook_fp.no_dollars`, each an array of
  `[price, quantity]` strings, sorted from low to high.
- **Both arrays are bids.** `yes_dollars` holds resting orders to buy YES, and `no_dollars` holds
  resting orders to buy NO. There are no ask arrays:
  - best YES ask = $1.00 − highest NO bid
  - best NO ask = $1.00 − highest YES bid
- **Listing prices can lag the book.** The `yes_ask_dollars` field on the `/events` listing often
  differs from the ask derived from the order book. The research scan uses listing prices to screen
  events quickly, and the live scanner checks the L2 book before it stores anything.

---

## Data files

| File | Contents |
|---|---|
| [`data/scan_summary.jsonl`](data/scan_summary.jsonl) | One row per research-scan pass: events scanned, mutually exclusive events, exhaustive events, arbs and near-misses found, duration. 813 rows. Early rows use the older field names `me_events`, `validated` and `near_misses`. |
| [`data/price_snapshots.jsonl`](data/price_snapshots.jsonl) | For each exhaustive event on each pass: total YES ask, gross edge and net edge. |
| [`data/near_miss_log.jsonl`](data/near_miss_log.jsonl) | Exhaustive events within 10¢ of break-even, sampled every 10th pass. Every entry is `KXNEXTSTATE-29`. |
| [`data/arb_log.jsonl`](data/arb_log.jsonl) | Written by an earlier version of the research scan, which logged gross-positive candidates. All 78 entries are `KXNEXTSTATE-29` at −3.5¢ net. The current version writes here only when net edge is positive, and it hasn't written since. |
| `dashboard/live_arbs.db`, `dashboard/dashboard.db` | Local SQLite copies of the detection store. 80 and 78 records, all `KXNEXTSTATE-29`, all negative after fees. |
| `data/scan_status_rest.json`, `data/scan_status_synthesis.json` | Written by the scheduled GitHub Actions scans on every run: what was scanned, whether pagination finished, and any errors. |

The dashboard's **Overview** and **Arb history** pages chart these files.

---

## Caveats

- **Short window.** The research scan ran for about 7.5 hours on one day, and the stored detections
  span four days. An arb that lasts a few seconds during a news event or just before settlement
  could exist and be missed at a 30-second cadence. A sub-second scanner on the live feed is the
  right tool for those, and it is what the live L2 scanner is built to be.
- **Page cap.** Each research pass read the first 6,000 open events from Kalshi's listing.
- **Listing prices.** The research scan screened events with listing prices, not the L2 book.
  Listing prices can lag, which tends to create false positives rather than hide real arbs.
- **No execution.** Nothing was traded. Real execution adds queue position, partial fills and leg
  risk between orders, all of which make a real edge smaller than the detected one.
- **Exploratory examples.** The non-exhaustive events in [section 2](#2-most-cross-market-arbs-are-non-exhaustive-events)
  come from exploratory runs, not from the committed logs.

---

## Conclusion

Kalshi's prices are internally consistent to within the cost of trading them.

- The order book rules out single-contract arbitrage completely.
- Market makers keep multi-outcome events and strike ladders consistent across markets.
- Taker fees of up to 1.75¢ per leg absorb any gap a multi-leg trade could capture.
- Almost every apparent arb is an event whose listed outcomes don't cover every possibility.

A real arb on Kalshi would be brief, a few cents at most, and gone in seconds. Catching one would
take a real-time L2 feed, sub-second detection and execution, and a fee schedule lower than what
retail traders pay. The more useful result of this project is the filter: a pipeline that can tell
a real pricing gap from a stale quote, a thin book or an incomplete outcome list, and shows that on
Kalshi none survive it.
