# Proposal: Z8 trap rule, narrowed to what JeaFx teaches

**Status: APPROVED 2026-12-16 ("Approve, C1 = 2"), built as D40** (`decision.md`).
The strategy doc on Drive still needs the owner's Z8 wording update.

## 1. The rule today

Strategy doc (`brave-strategy-v1.md`, section 3):

> Z8 | TRAP: skip any zone that has an unfilled imbalance behind it (toward
> the extreme). Trade the zone with nothing left behind it | Ep.4 22:51, 23:31

Code (AGENT #14, `scripts/zone_rules.py` `trap_gap`, called from
`scripts/zone_scan.py`): a zone is rejected if **any** same-direction
imbalance, of any size, formed **after the H1 protected level** and still
unfilled when the zone becomes valid, lies at least partly beyond the zone's
far edge.

Two choices in that code are the agent's, not JeaFx's:
- **Lookback = H1 protected level**, mapped to M15/M5. On the calibration
  charts it reached 24 to 3,174 bars back.
- **Any imbalance counts**, whether or not it leads into a zone.

## 2. What the source says

From the owner's timestamped YouTube transcripts (2026-12-16). Paraphrased.

| Point | Source | What he says |
|---|---|---|
| Skip, not just caution | Ep.4 24:01–24:29 | He enters at the true zone, not the trap zone, and does not trust the trap zone or put a stop where open imbalance remains. |
| | Ep.4 12:12–12:35, 14:08–14:16 | With two zones in a leg he focuses on the extreme one; no trade until the imbalance into it is fully closed. |
| What a trap is | Ep.4 22:40–23:12 | A zone with imbalance that looks good but is an inducement: less likely to react. |
| What counts behind it | Ep.4 23:21–23:28 | A zone whose impulse broke no structure is "no interest"; one that broke structure is. |
| | Ep.4 23:45–23:54, 25:14–25:23 | The imbalance matters because it leads back to where the impulsive, structure-breaking move began. |
| Size | Ep.4 23:28–23:45, 25:06–25:14 | Tiny imbalances count: 1 pip or 100 pips, equally relevant. |
| How far back | Ep.4 21:38–21:46, 14:24–14:32 | Counted within the current leg, from the high of the move. |
| | Ep.4 9:21–9:37; Ep.3 37:21–37:36 | Extreme zone = the furthest zone in the current leg. |
| Where a leg starts | Ep.2 10:07–10:41, 27:35–27:40 | The leg is bounded by the structural high/low of the impulsive move (the protected level); internal structure does not count (Ep.2 15:51–17:21, 25:17–26:34). |
| Filled = written off | Ep.4 10:07–10:46, 11:55 | A zone whose imbalance a wick has filled is written off. |
| Gap touching the far edge | Ep.3 32:51–33:21, 34:24–34:47 | The zone extends over a *later* candle's wick, never an earlier one; an earlier candle's imbalance stays outside the zone. |

## 3. The change

Replace AGENT #14 with:

> **Z8 (proposed):** skip the zone if, when it becomes valid, there is an
> unfilled same-direction imbalance behind it (at least partly beyond its far
> edge) that
> (a) formed at or after the **protected level on the zone's own timeframe**
> (M15 or M5) as it stood at the zone candle, and
> (b) belongs to the imbalance run of **another zone whose impulse broke
> structure (Z5)** by that moment.
> Any size counts.

Unchanged: same direction only, any size, checked when the zone becomes
valid, the zone itself never trades if Z8 fails. The zone behind it is judged
by the rules on its own.

**Owner choice needed (C1):** when the zone-timeframe trend at the zone
candle is against the zone (so there is no zone-timeframe protected level on
the right side), what is the lookback? Options:
1. Fall back to the H1 protected level (today's behaviour).
2. Use the last significant swing on the zone timeframe (the S2 swing high
   for supply, low for demand).
3. Treat it as a structure conflict and skip the zone.

Of the 8 calibration charts this applies to one (chart 05).

## 4. Measured effect (read-only, 8 Z8 charts of the calibration review)

Same MT5 history and end time as the review (2026-12-14 13:48 UK), all 40
picks checked identical. Costs ASSUMED 0.2 pips (not used by Z8).

| Chart | Owner's call | Today | Proposed | Why |
|---|---|---|---|---|
| 02 GBPUSD M15 | yes | reject | **pass** | Its 3 imbalances lead into no structure-breaking zone |
| 05 USDJPY M5 | yes | reject | depends on C1 | Option 2: pass; option 1: reject |
| 12 EURUSD M5 | yes | reject | reject | Zone 08:45 broke structure, 4.6 pips / 50 bars behind |
| 14 USDJPY M15 | yes | reject | reject | Zone 03:15 broke structure, 1.3 pips / 2 bars behind |
| 21 EURUSD M15 | yes | reject | reject | Zone 15:30 broke structure, 5.0 pips / 5 bars behind |
| 23 USDJPY M15 | yes | reject | reject | Zone 03:15 broke structure, overlapping the far edge |
| 29 EURUSD M15 | unsure | reject | reject | Zone 15:15 broke structure, overlapping the far edge |
| 35 GBPUSD M15 | unsure | reject | reject | Zone 16:00 broke structure, overlapping the far edge |

Adding a trend check on the zone behind (closer to lever 5) changed no
verdict.

**Read this honestly:** a narrow fix. On these charts it flips 1 (2 with C1
option 2). The other rejections are "staircases": another structure-breaking
zone sits just behind, which is the case JeaFx calls a trap. The owner's
"yes" on 14, 21 and 23 goes against the source.

**Measured after approval (full 6-month scan, counts only):** setups 28 ->
152 (0.21 -> 1.15 per day), valid zones 196 -> 2,392. On the whole scan this
is NOT a narrow fix: the 8 review charts under-stated it, because most Z8
rejections there were staircases, while across all zones most traps came
from imbalances that never broke structure or lay outside the current leg.

## 5. If approved: what gets built

1. Read-only first: run the full `zone_scan.py` with the proposed Z8 as a
   lever (counts only) and add it to the levers report, next to today's rule.
2. `zone_rules.trap_gap`: lookback from the zone-timeframe protected level
   (with the C1 option), and only imbalances of zones that broke structure.
3. `zone_scan.py` AGENT_CHOICES #14 rewritten; the scan report header shows it.
4. Tests in `tests/test_zone_rules.py`: a trap from a structure-breaking zone
   rejects; an imbalance from a zone without a break does not; an imbalance
   before the zone-timeframe protected level does not; a 0.1-pip imbalance
   still counts.
5. `calibration_review.py`: the Z8 step text and the chart lookback follow
   the new rule.
6. `decision.md` D40; `handover.md` updated.
7. Owner updates `brave-strategy-v1.md` Z8 wording and citations (Drive).

Allowed now: strategy v1 is not frozen and no trade has been placed; section
10 of the strategy doc permits rule changes before trade 1 based on
calibration and setup counts, never on profit.

## 6. Related, not part of this proposal

- **Extreme-zone-only limits (Ep.3 37:21–40:07, also 38:22–38:53):** limit
  orders only at the extreme zone of the leg; middle zones need a
  lower-timeframe structure shift first, which v1 does not do. This explains
  most of the remaining Z8 rejections and may deserve its own rule and
  citation. Separate decision.
- **S4 citation:** the doc cites Ep.2 06:37 and 09:05, which define trend
  phases and the term BOS. The protected level is at Ep.2 10:07–10:41 and
  27:35–27:40.
- Items already parked by the owner: #06 target of 0.2 pips (Section 6),
  minimum zone height (#13, #15), costs still ASSUMED.

## 7. Approval

To approve, write in chat or below: **"Z8 proposal approved, C1 = option N"**
(or name the changes you want).

Owner decision: Approve, C1 = 2. Date: 2026-12-16
