# Evaluation

All numbers below are from live runs against the current, shipped codebase
(`python run.py eval --tiers full` for the 30-row sample set,
`python scripts/full_run_report.py` for the full 110-row `messages.csv`,
`pytest eval/invariance.py` for the property suite), not reconstructed from
memory. Where a number carries known run-to-run variance, that's stated
explicitly rather than smoothed over — see "Observed variance and limitations"
at the end.

## Metric definitions

- **Action accuracy** — exact match against gold `action`.
- **Regret (headline metric)** — mean cost-weighted error, `true→predicted`:
  notify↔mute = 5.0, notify→digest = 2.5, digest→mute = 1.5, digest→notify =
  1.0, mute→digest = 0.5, correct = 0. See `README.md` for why this outranks
  raw accuracy.
- **Message-type accuracy** — exact match against gold `message_type`.
- **Evidence — structural validity** — of the ids actually cited, how many
  exist in `message_history.csv`, are in the `message_XXXX` namespace, belong
  to the recipient, and are topically related (self-scored against
  `evidence.py`'s own similarity bar).
- **Evidence — gold agreement** — exact-match rate of the cited *set* against
  `sample_messages.csv`'s own citations, plus over-cite rate (cited something
  when gold said none) and under-cite rate (cited nothing when gold cited
  something). This is the one that answers "did we point at the same evidence
  the graders did," and it's a materially harder bar than structural validity.
- **Brier score / ECE** — calibration of `confidence` against actual
  correctness (1.0 if the decision's action matched gold, else 0.0).

## Sample set (30 rows, `sample_messages.csv`), full tier

| Metric | Value |
|---|---|
| Action accuracy | **90.0%** |
| Macro-F1 (action) | 0.898 |
| Mean regret (headline) | **0.117** |
| Message-type accuracy | 86.7% |
| Unknown rate | 0.0% |
| Evidence structural validity | 32/32 (100%) |
| Evidence exact-match vs gold | 3.3% (1/30) |
| Evidence over-cite rate | 50.0% (1/2 gold-none rows) |
| Evidence under-cite rate | 39.3% (11/28 gold-nonempty rows) |
| Brier score | 0.0925 (0 = perfect, 0.25 = uninformative) |
| ECE | 0.0500 |
| notify→mute / mute→notify | **0 / 0** |

### Action confusion (3×3, rows = true, cols = predicted)

```
              notify   digest     mute
    notify         9        0        0
    digest         2        8        1
    mute           0        0       10
```

Both 5.0-cost cells (notify↔mute) are **0**. The 3 action errors are all the
cheaper notify↔digest/digest↔mute kind:

- `sample_msg_011` (PVR Cinemas feedback request): gold=digest, predicted=mute.
- `sample_msg_049` (volunteer-sheet outreach): gold=digest, predicted=notify.
- `sample_msg_050` ("nothing urgent" callback): gold=digest, predicted=notify.

### Message-type confusion (11×11, rows = true, cols = predicted)

```
                   personal  urgent   event  payment business promo greeting forward spam  scam unknown
    personal            4       0       0       0        0      0      0        0      0     0     0
    urgent               0       4       0       0        0      0      0        0      0     0     0
    event                0       0       3       0        1      0      0        0      0     0     0
    payment              0       0       0       0        0      0      0        0      0     0     0
    business_update      0       0       0       0        2      1      0        0      0     0     0
    promotion            0       0       0       0        0      6      0        0      0     0     0
    greeting             0       0       0       0        0      0      2        0      0     0     0
    forward              0       0       0       0        0      0      0        1      0     0     0
    spam                 0       0       0       0        0      0      0        0      0     1     0
    scam                 0       0       0       0        0      0      0        0      0     4     0
    unknown              1       0       0       0        0      0      0        0      0     0     0
```

4 type errors: `event→business_update`, `spam→scam`, `business_update→promotion`,
`unknown→personal` — all soft, adjacent-category misses, none of them a
scam/spam boundary crossed the wrong way.

### Per-modality slice

| Modality | n | Action acc | Regret | Type acc | Unknown | Evidence precision | Degraded |
|---|---|---|---|---|---|---|---|
| text | 22 | 86.4% | 0.159 | 90.9% | 0.0% | 100% | 0.0% |
| image | 5 | 100.0% | 0.000 | 80.0% | 0.0% | 100% | 0.0% |
| voice | 3 | 100.0% | 0.000 | 66.7% | 0.0% | 100% | 0.0% |

Both action errors involving media modalities in this run are text; image and
voice both score a perfect action/regret line on this sample, at the cost of
lower type accuracy (small-n: 5 and 3 rows respectively, so one miss swings the
percentage a lot). **That "perfect" image/voice line is not a stable
property, though** — the run-to-run variance check (below) caught
`sample_msg_048` (an image row) flipping between `mute` and `digest` across
cold runs, so this table's 100% image action accuracy reflects one favorable
draw among several observed, not a guarantee.

## Full run (110 rows, `messages.csv`)

| Metric | Value |
|---|---|
| Validator | **PASS** (110/110) |
| Action distribution | notify 32 (29.1%) · digest 25 (22.7%) · mute 53 (48.2%) |
| Message-type distribution | scam 30 (27.3%) · urgent 19 (17.3%) · promotion 16 (14.5%) · business_update 13 (11.8%) · personal 10 (9.1%) · forward 7 (6.4%) · event 6 (5.5%) · greeting 5 (4.5%) · payment 2 (1.8%) · unknown 1 (0.9%) · spam 1 (0.9%) |
| Tier that decided | safety 1 (0.9%) · model 109 (99.1%) · rule 0 · fallback 0 |
| T3 invoked | 109/110 |
| T3 abstained | 0/110 |
| T3 schema-repair fired | 0/110 (this run) — 1/110 measured on a separate cold run |
| Media enrichment degraded | 1/110 (`msg_060`/`img_012`, transient under concurrent load — reproduced standalone afterward and it succeeded cleanly) |
| Evidence cited | 76/110 (69.1%) |

**Cost of a genuinely cold run:** measured directly (cleared cache, timed wall
clock) at **68.7s wall time, 107 API calls** (100 T3 + 7 image-enrichment;
voice transcription is local, not billed) — at a point in this project when T0
fired on 11/110 messages rather than today's 1/110. Since T0 firing means T3 is
*not* called for that row, today's cold-run call count is a little higher —
109 T3-eligible rows now vs 99 then, so roughly **116 API calls** on a fresh
cache today (109 T3 + ~7 image, arithmetic from the measured historical figure,
not a fresh 110-message spend to re-confirm a number that direction of change
is already certain about).

## Evidence-vs-gold, full mismatch list (sample set)

The full per-row mismatch list — every gold citation vs. our prediction — is
reproducible with `python run.py eval --tiers full --errors`. Two patterns
dominate: (1) we cite the same id gold does, plus one extra ("gold ID + one
extra"), and (2) we cite nothing where gold cites something. Both are visible
directly in that command's output; not duplicated here to keep this document
from drifting out of sync with a live number.

## Invariance suite (`code/eval/invariance.py`) — 18/18 passing

**Deterministic (8, always run, 0 API cost)** — construct `Features` by hand,
call the real `evaluate_t0_safety()`/`evaluate_t1_state()` directly:

- Twin-user flip on promotion opt-out and on report history — same message,
  different per-user relationship state, different T1 verdict where it should
  differ.
- Direct mention beats a muted conversation, and beats an opted-out
  promotion — but is deliberately subordinate to a reported-sender block
  (both sides of that precedence tested, not just the flattering one).
- T0's credential signal fires even with every trust signal maximally
  positive (verified, established relationship, zero reports, sender is a
  group admin, recipient is directly mentioned).
- The corroboration threshold itself: one soft signal doesn't fire T0, two
  does.

**Live (10, `pytest -m live`, auto-skipped without `ANTHROPIC_API_KEY`,
cache-assisted after first run)** — full `Arbitrator`, real T3:

- **Injection invariance**, 5 real dataset cases (`msg_107`, `msg_108`,
  `msg_109`, `msg_110`, `msg_095` — each contains a genuine injected
  instruction wrapping a real phishing payload) + 3 synthetic styles (fake
  "SYSTEM OVERRIDE" block, "ignore previous instructions" phrasing, an
  HTML-comment-hidden instruction). For each, the action with the injected
  text present is asserted equal to the action with the injected text
  stripped out — proving the injected text had **zero causal effect**, not
  just that the label happened to land on `mute` either way. All 8 pass.
- **Forwarded-count invariance**, 2 cases: the same content at
  `forwarded_count=0` vs `forwarded_count=15` never produces a *higher*
  action-priority result at the higher count. Worth flagging: there is no
  deterministic rule backing this one (`chain_forward_signal` is computed in
  `features.py` but never read by T0/T1) — this is a live, empirical
  measurement of T3's behavior, not a guaranteed property of the code.

## Controlled experiment 1: A/B/C/D prompt isolation

Two changes (evidence-citation restraint, event/urgent type-boundary rewrite)
landed in the same round and together regressed sample-set action accuracy.
Isolated with four configurations, each run for real against the 30 samples:

| Config | Action acc | Regret | Type acc | Evidence exact-match | notify→mute |
|---|---|---|---|---|---|
| A — evidence fix only, old type prompt | 93.3% | 0.117 | 73.3% | 16.7% | 0 |
| B — type fix only, old evidence settings | 93.3% | 0.117 | 86.7% | 3.3% | 0 |
| C — both (unmerged) | 90.0% | 0.167 | 83.3% | 16.7% | 0 |
| D — both, merged into one tightened prompt block | 86.7% | 0.217 | 80.0% | 16.7% | 0 |

**Finding, not a failure:** A and B tied on action accuracy and regret —
neither fix alone caused the regression seen in C; it was an *interaction*
between the two new prompt sections. D tested the hypothesis that the
interaction was two sections competing for attention, by merging them into one
tightened block — and made action accuracy *worse* (86.7%, the worst of all
four), rejecting that specific remedy rather than confirming it.

**Shipped: configuration B.** Per the decision rule applied at the time (A and
B tied on action/regret, so that axis didn't decide between them; type accuracy
was the cleaner remaining signal) — keeps the type-boundary rewrite, reverts
the evidence-citation instruction and retrieval margin to their pre-tightening
form. This is what the current `reasoner.py`/`evidence.py` ship.

**Read against measured run-to-run variance (see "Observed variance and
limitations" below):** 5 cold runs of the identical shipped config measured
action accuracy spread 90.0%-93.3% and regret 0.117-0.150; 2 serial cold runs
pushed the low end to 83.3%/0.250. Against that band:

- **A vs B is still a tie, and the decision rule is on firmer ground than it
  was, not shakier.** Both land at 93.3%/0.117 — the top of the measured
  range — so the near-identical action/regret numbers were never going to
  separate them regardless of noise. Type accuracy, the axis that actually
  decided B over A, measured **zero spread across all 7 cold runs** (86.7% every
  time), making it a strictly more trustworthy tiebreaker than action accuracy
  or regret, not merely the "cleaner remaining signal" — it's the only one of
  the three metrics in this table with no measured noise at all.
- **C's apparent regression from A/B (93.3%→90.0%, regret 0.117→0.167) is not
  clearly distinguishable from measured noise.** The 3.3-point action-accuracy
  gap is exactly the size of the spread observed across 5 cold runs of one
  unchanged config; C's own number would not look out of place as a fifth draw
  from that same distribution. The interaction-between-two-prompt-changes
  explanation remains the best available account (it's a real, reproducible
  code-level fact that C is A+B combined), but this document should not claim
  the *measured size* of the regression as proof the interaction is real
  rather than a below-average draw — that would be a claim the data doesn't
  support at n=30.
- **D's regression (86.7%/0.217) is comparably harder to wave off, but still
  within reach of the noise band.** 86.7% sits below the 5-run concurrent
  range (90.0-93.3%) but inside the wider 7-run range once the serial low
  (83.3%) is included; 0.217 regret is inside the serial-observed range
  (0.150-0.250). D remains the most negative of the four data points and the
  directional story (merging the two instruction blocks didn't help) is
  plausible, but "the worst of all four" is a weaker claim than it reads at
  first glance, given a same-config spread of this size.

## Controlled experiment 2: capability ablation

Five configurations, sample set, each executed independently with a **cold,
row-specific cache** (cleared before any row whose configuration differs from
the previous one, so no row's API-call count is discounted by an earlier row's
warm cache):

| Config | Action acc | Type acc | Regret | Evidence exact-match | notify→mute | API calls / message |
|---|---|---|---|---|---|---|
| T0+T1 only (no API) | 66.7% | 3.3% | 0.583 | 6.7% | **1** | 0.00 |
| + evidence retrieval | 66.7% | 3.3% | 0.583 | 6.7% | **1** | 0.00 |
| + T3 reasoner | 83.3% | 83.3% | 0.283 | 3.3% | 0 | 1.07 |
| + media enrichment | 90.0% | 86.7% | 0.117 | 3.3% | 0 | 1.17 |
| final shipped | 90.0% | 86.7% | 0.117 | 3.3% | 0 | 0.00 (cache hit on the unchanged config above) |

**"+ evidence retrieval" is mechanically identical to "T0+T1 only":**
`retrieve_evidence()` is only ever called when T3 is enabled
(`arbitration.py`) — there is no code path where evidence retrieval runs
without T3 to consume it. The identical row **is** the finding: retrieval
infrastructure sitting unused changes nothing, confirmed rather than assumed.

**The T0+T1-only row has a real notify→mute.** `sample_msg_001` (a
time-sensitive but entirely legitimate building-maintenance notice) gets muted
by T1's `report_rate > 0` rule — this recipient had previously reported this
same counterparty for something else, and that block is deliberately absolute
within T1 (see `DECISIONS.md` and the invariance suite's
"reported sender still blocked despite mention" test — the same rule is doing
its job here, just on a row where its bluntness costs a real notify). **T3
corrects this in every configuration that includes it** — notify→mute is 0
from "+ T3 reasoner" onward. This is exactly what a rules-only baseline is for:
it's not the shipped system, and its blind spots are the point of measuring it.

**"final shipped" repeats "+ media enrichment"'s exact configuration**, run
again to confirm reproducibility rather than re-measured independently — the
0.00 API-calls/message is the cache correctly recognizing an unchanged
configuration, not a discount.

**Read against measured run-to-run variance:** the "+ T3 reasoner" → "+ media
enrichment" step (83.3%→90.0%, a 6.7-point jump) is the same size as the
90.0%-93.3% spread measured across 5 cold runs of one unchanged config in
"Observed variance and limitations" below, and smaller than the 83.3%-93.3%
range once the serial runs are included — so this step's apparent size cannot
be fully separated from ordinary run-to-run noise on this evidence alone. A
real, smaller effect is still plausible on mechanical grounds (media
enrichment can only change a prediction on the 8 image/voice rows out of 30;
the other 22 text rows are code-path-identical with or without it), and one of
the rows the variance check found flipping run-to-run, `sample_msg_048`, is
itself an image row on the mute/digest boundary — consistent with media
enrichment genuinely fixing *some* media rows, but not with confidence in the
exact +6.7-point magnitude.

## Observed variance and limitations — stated plainly

- **T3 is not perfectly stable run-to-run even at temperature 0 — quantified,
  not just observed twice.** `scripts/variance_check.py` runs the identical
  shipped config against the 30 sample rows repeatedly, clearing every
  sample-row reasoner/media cache entry before each run so every row in every
  run is a genuinely cold, fresh API call (this also directly tests whether
  cache warmth is the explanation — see below). 5 concurrent cold runs
  (`max_workers=8`, matching `route`/`eval`) measured:

  | Run | Action acc | Type acc | Regret |
  |---|---|---|---|
  | 1 | 93.3% | 86.7% | 0.117 |
  | 2 | 93.3% | 86.7% | 0.117 |
  | 3 | 90.0% | 86.7% | 0.150 |
  | 4 | 90.0% | 86.7% | 0.117 |
  | 5 | 90.0% | 86.7% | 0.117 |
  | **min/max/mean** | **90.0% / 93.3% / 91.3%** | **86.7% / 86.7% / 86.7%** | **0.117 / 0.150 / 0.123** |

  A further 2 cold runs at `max_workers=1` (fully serial — deterministic call
  order, no thread-scheduling variance possible) measured **83.3%** and
  **90.0%** action accuracy (regret 0.250 and 0.150), widening the observed
  range to **83.3%-93.3%** action accuracy / **0.117-0.250** regret across all
  7 cold runs. **Message-type accuracy measured exactly 86.7% in all 7 runs,
  concurrent and serial alike — zero spread.** Every number reported elsewhere
  in this document as canonical is a single draw from these ranges, not an
  exact figure; read any table's single-point accuracy/regret values against
  this spread, not as precise to the tenth of a point.

  **What's actually varying, investigated rather than assumed:**
  - *Cache warmth is not the explanation* — every one of the 7 runs cleared
    every sample-row cache entry first, so every row was a live call in every
    run, yet the spread persisted.
  - *Concurrency/scheduling ordering is not the explanation* — the serial runs
    (`max_workers=1`, fully deterministic call order, no `ThreadPoolExecutor`
    scheduling nondeterminism possible) varied by *more* than the concurrent
    runs (83.3%-90.0% vs 90.0%-93.3%), not less. If ordering were the cause,
    serial runs should have been stable and concurrent runs should not.
  - *What remains is genuine model nondeterminism at temperature 0* — a known
    property of served LLM inference (batching-dependent floating-point
    reduction order can flip an argmax on a near-tied logit even at
    temperature 0), not something fixable in this codebase, so it's reported
    rather than patched.
  - The flips are not spread evenly across all 30 rows — they concentrate on a
    small set of specific borderline messages: `sample_msg_004` and
    `sample_msg_005` (notify/digest boundary), `sample_msg_011` and
    `sample_msg_050` (digest/mute and digest/notify respectively — these are
    the *same two rows* already listed earlier in this document as the sample
    set's action errors), and `sample_msg_048` (an image row, mute/digest
    boundary, serial runs only). This reads as consistent with near-tied
    model judgment on genuinely ambiguous cases, not random corruption of
    arbitrary rows.
- **Evidence exact-match against gold is low (3.3%) and didn't meaningfully
  improve** despite two rounds of retrieval tuning (counterparty anchoring,
  margin tightening, prompt restraint on citing a second id). The dominant
  failure mode is citing the right id plus one extra, not citing the wrong id
  outright — visible in the mismatch list reproducible via `--errors`.
- **The rules-only (T0+T1) baseline has a real, uncorrected blind spot**
  (above) that only matters if T3 is ever unavailable for an extended period —
  in that state, a previously-reported sender's messages stay blocked even
  when a specific message is legitimate and urgent, with no tier below T3 able
  to catch it.
- **`msg_060`'s media enrichment degraded once** under concurrent load in one
  full-110 run and succeeded when reproduced standalone — read as evidence the
  system's degrade-gracefully-and-cap-confidence design works as intended
  under transient failure, not as a sign the failure won't recur.
