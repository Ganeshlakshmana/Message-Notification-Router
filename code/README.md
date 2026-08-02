`unzip code.zip -d code && cd code && python run.py demo`

# Message Notification Router

For every WhatsApp message in `dataset/messages.csv`, decide `notify`
(interrupt now), `digest` (show later), or `mute` (suppress) — plus a
`message_type`, a `reason`, a `confidence`, and supporting
`evidence_message_ids`. Three tiers: deterministic safety rules (T0,
non-overridable), deterministic state rules (T1), and one Claude call per
message (T3) that judges action, type, reason, and evidence together. See
`ARCHITECTURE.md` for the full design and `EVALUATION.md` for every number
behind the claims below.

## Why regret, not accuracy, is the number that matters

Two systems can have identical action accuracy and very different real costs,
because not all mistakes cost the same. Muting an urgent message and
interrupting someone with junk (notify↔mute) are both severe; delaying a
notify to digest is annoying but recoverable; digesting something that
should've been muted is nearly free. **Regret** scores every action error by
what it actually costs (`true→predicted`): notify↔mute = 5.0,
notify→digest = 2.5, digest→mute = 1.5, digest→notify = 1.0,
mute→digest = 0.5. This is why `notify↔mute count` gets called out as its own
column below, separately from accuracy — it's the one cell that's expensive
regardless of how the aggregate score looks.

## What each component earns

Sample set (30 rows), each row executed independently against the current
codebase with a cold, row-specific cache (full methodology and two additional
controlled experiments — an A/B/C/D prompt-interaction isolation, and this
ablation's complete numbers including per-modality and calibration — in
`EVALUATION.md`):

| Config | Action acc | Type acc | Regret | Evidence exact-match | notify↔mute | API calls / msg |
|---|---|---|---|---|---|---|
| T0+T1 only (no API) | 66.7% | 3.3% | 0.583 | 6.7% | **1** | 0.00 |
| + evidence retrieval | 66.7% | 3.3% | 0.583 | 6.7% | **1** | 0.00 |
| + T3 reasoner | 83.3% | 83.3% | 0.283 | 3.3% | 0 | 1.07 |
| + media enrichment | 90.0% | 86.7% | 0.117 | 3.3% | 0 | 1.17 |
| **final shipped** | **90.0%** | **86.7%** | **0.117** | 3.3% | **0** | — |

Two things worth reading directly off this table rather than the summary: "+
evidence retrieval" is byte-identical to "T0+T1 only" because
`retrieve_evidence()` is never called unless T3 is enabled — there's no code
path where it runs unused, so this row proves that, it doesn't just claim it.
And the rules-only baseline has a real notify→mute (a legitimate,
time-sensitive building notice muted because T1's report-history block is
deliberately absolute) — T3 corrects it in every configuration from "+ T3
reasoner" onward. On the full 110-row `messages.csv`, the shipped system
validates clean (110/110) with `notify→mute` and `mute→notify` both `0`.

## Setup

If you followed the unzip-and-run command above, you're already in the right
directory. Cloning the repo instead:

```bash
cd code
pip install -r requirements.txt
```

Create `.env` (or export directly) with your key — never hardcode it:

```
ANTHROPIC_API_KEY=sk-...
```

`dataset/` is excluded from the submitted zip and needed only for `route`,
`validate`, and `eval` below (not `demo`) — drop it in either alongside this
file (the layout after unzipping) or one level up (this repo's own dev
layout, `code/` and `dataset/` as siblings); `run.py` checks both.

## Running it

```bash
python run.py route                        # full pipeline -> dataset/output.csv
python run.py validate                      # checks output.csv against the submission contract
python run.py eval --tiers full --errors    # score against sample_messages.csv, list every error
python run.py eval --tiers rules            # T0+T1 only, no API key needed
python run.py explain --message-id msg_064  # full decision trace for one message
python run.py demo                          # offline: no dataset/, no API key -- see below
```

`eval --tiers rules` and `demo` need no `ANTHROPIC_API_KEY` at all — the first
because T0/T1 are pure code, the second because it replays cached
Claude/media results committed under `tests/fixtures/replay_cache/`.

### The offline demo

`python run.py demo` routes 7 synthetic messages committed under
`tests/fixtures/` (text, image, voice, an unambiguous scam, and a
verified-business-with-a-mismatched-domain case that should *not* get muted)
entirely offline, via `router/replay.py` — the same `Reasoner`/`MediaEnricher`
classes the real pipeline uses, subclassed to serve from a committed cache
instead of a live call, so it's proof the *shipped* routing code runs
standalone, not a separate mock. Verified with the exact command at the top of
this file: fresh `code.zip`, extracted to a brand-new directory, one `cd`, no
`dataset/` anywhere nearby, no `.env`, `ANTHROPIC_API_KEY` explicitly unset —
`python run.py demo` works first try, 0 API calls.

### Tests

```bash
pytest eval/                    # everything, including 18 property tests (eval/invariance.py)
pytest eval/ -m "not live"      # skip the ones needing a live API call (8 deterministic tests remain)
```

## Further reading

- **`ARCHITECTURE.md`** — the tier ladder, abstention semantics, why T0 is
  code and non-overridable, the quarantine/untrusted-content design, and the
  prompt-injection threat model.
- **`EVALUATION.md`** — full metric set, both confusion matrices,
  per-modality slices, calibration, the invariance suite, and both controlled
  experiments in full.
- **`DECISIONS.md`** — every non-obvious design call, in the order it was
  made, with the reasoning and the trade-off accepted.
