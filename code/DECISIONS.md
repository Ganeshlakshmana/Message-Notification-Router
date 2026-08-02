# Design decisions

Chronological log of the non-obvious calls made while building this router, each
with the reasoning and the trade-off accepted. See `ARCHITECTURE.md` for how these
fit together structurally and `EVALUATION.md` for the numbers behind each one.

---

### D1 — Regret, not action accuracy, is the headline metric

**Decision:** Score routing quality primarily on a cost-weighted regret metric
(notify↔mute = 5.0, notify→digest = 2.5, digest→mute = 1.5, digest→notify = 1.0,
mute→digest = 0.5, direction = true→predicted), with action accuracy, type
accuracy, and evidence quality reported alongside but not optimized for directly.

**Why:** Every routing action confusion costs a different amount in the real
product. Missing an urgent message by muting it (notify→mute) and interrupting
someone with junk (mute→notify) are both severe; delaying a notify to digest is
annoying but recoverable; digesting something that should've been muted is
nearly free. Two systems with identical action accuracy can have very different
real costs depending on *which* errors they make. See `README.md` for the full
argument.

---

### D2 — T3's disk cache is keyed by a hash of the full prompt payload, not `message_id`

**Decision:** `Reasoner`'s cache key is `sha256(message_id + model + system_prompt
+ user_prompt)`, not `message_id` alone.

**Why:** message_id-only caching silently reused a stale verdict the first time
prompt-building changed (media enrichment landing changed what the prompt said
for image/voice messages, but the old cache didn't know that). A payload hash
invalidates automatically on any change to context, evidence, features, or the
system prompt itself — no manual cache-clearing step to remember or forget.
**Trade-off:** cache entries don't survive a prompt wording change, even a
cosmetic one — every prompt edit re-spends tokens on the next run. Accepted:
silent staleness is worse than an extra API call.

---

### D3 — Evidence retrieval is anchored to the message's counterparty, capped at one unless near-tied

**Decision:** `retrieve_evidence()` hard-filters candidates to the same
business/group/sender as the message before ranking (not the recipient's whole
history), and returns exactly one candidate unless a second scores within 0.02
of the top one.

**Why:** Two false-positive-prone weaknesses this specifically fixed: (1) a
textually-similar message from an unrelated sender used to be able to outrank a
weaker match from the *right* sender, since the original scorer ranked across
the whole history; (2) T3 tended to cite two evidence IDs when one would do,
which never matches gold (sample_messages.csv cites exactly one in the large
majority of rows). **Trade-off:** the margin went 0.1 → 0.02 → back to 0.1 (see
D6) — the tight margin alone didn't survive contact with a combined prompt
change; see the A/B/C/D isolation table in `EVALUATION.md`.

---

### D4 — T0 negative evidence, generalized (superseded twice — see D7 for final form)

**First cut:** unsubscribe-footer text + verified + established relationship
suppresses a soft T0 signal (the sample_msg_007 fix: a verified travel business's
legitimate marketing tripped the domain-mismatch check because it sent through a
WhatsApp link-shortener domain instead of its own).

**Why it wasn't enough:** two more false positives of the *same shape* (msg_086,
msg_041 — verified/established senders, mismatched-but-legitimate domains) didn't
have unsubscribe footers, because they were transactional/survey content, not
marketing. The guard's dependence on message *content type* was the bug. Fixed
in D7 by keying negative evidence to sender *reputation* instead.

---

### D5 — T1 gains a de-escalation guard and a first-contact guard

**Decision:** Explicit de-escalation language ("nothing urgent", "no rush", "talk
tomorrow") suppresses T1's urgency-driven notify branches; a stranger's first
message never earns an automatic notify from those same branches. An explicit
`@mention` is exempt from both — a deliberate signal, not an inference.

**Why:** T1's admin/verified-sender notify heuristics didn't previously check
whether the sender or the content was actually pushing for attention; a
first-time verified sender with generic urgent-sounding copy, or a message that
explicitly says it's not urgent, shouldn't auto-notify just because of who's
group role.

---

### D6 — Type-boundary sharpening and evidence-citation restraint, isolated by A/B/C/D experiment

**Decision:** Rewrote the event/urgent type boundary as a purpose test (event =
the schedule/logistics change **is** the point of the message; urgent = content
demands immediate action) and tightened T3's evidence-citation instruction to
"cite one by default." Landed together, then **isolated** because the combined
change regressed sample-set action accuracy (93.3% → 90.0%) while each fix
alone did not.

**Finding, not a failure:** a 4-way controlled experiment (A: evidence fix
alone, B: type fix alone, C: both, D: both merged into one tightened prompt
block) found A and B tied on action accuracy/regret — the regression was an
*interaction* between the two new prompt sections, not either one's content.
D (merging the two sections to reduce "competition for attention") made it
*worse*, not better, rejecting that specific fix for the interaction. **Shipped:
B** — keeps the type-boundary fix, reverts the evidence-citation instruction and
margin to their pre-tightening form, since type accuracy was the cleaner
tiebreaker once action/regret tied. Full table in `EVALUATION.md`.

---

### D7 — T0 restructured: corroboration for soft signals, negative evidence generalized to reputation

**Decision:** Split T0's signals into two classes. **Hard** (fire alone, no
corroboration): `credential_request_signal`, and payment-lure language from a
first-contact sender. **Soft** (`scam_signal`/`phishing_signal`,
`lookalike_domain_signal`, `payment_signal`): none of these fires T0 alone
anymore — firing requires **two or more**, independently true. Negative
evidence generalized from D4's content-dependent form to four reputation
factors — verified, established relationship, report count below a configured
threshold, sender domain matching a configured allowlist of legitimate
messaging-platform shorteners — requiring **two of four**, matching the same
corroboration principle on the exonerating side.

**Why:** the root cause across all three known T0 false positives (msg_086,
msg_041, msg_042) was a *single* heuristic signal being sufficient to fire a
non-overridable tier. Domain mismatch alone, or one keyword alone, isn't
specific enough on its own — corroboration is.

**Explicit trade-off, stated up front:** anything that stops firing T0 falls
through to T1/T3 rather than being cleared outright — demotion, not exoneration.
Measured on the full 110-row set: T0 fires dropped 11 → 1, while the aggregate
scam rate barely moved (30.0% → 29.1%) and every one of the demoted fraud rows
was still independently caught and muted by T3. Full breakdown in
`EVALUATION.md`.

---

### D8 — `domain_used_by_sender` is T0-only plumbing; kept out of `Features`

**Decision:** T0's negative-evidence guard reads `domain_used_by_sender` off
`RoutingContext.business` directly, not off a `Features` field.

**Why:** `Features` is what gets rendered into T3's prompt. Adding this field to
`BusinessFeatures` once (to satisfy D7's guard) made it appear in *every*
business-context message's prompt, not just the ones near a T0 decision, and
measurably flipped two unrelated borderline T3 verdicts on the sample set —
confirmed by reverting the field and reproducing the exact prior byte-for-byte
prompt (29 of 30 rows hit the pre-existing cache on the very next run). General
rule extracted from this: T0-only inputs should never ride along on a
general-purpose data structure that something else renders.

---

### D9 — Media enrichment: content-hash cache, degraded fallback, confidence cap

**Decision:** Image OCR and voice transcription results are disk-cached by the
file's sha256 (not by message_id — the same photo/voice-note can be referenced
by many messages). Any enrichment failure degrades to an empty "null_media"
result rather than raising, and `arbitration.py` caps confidence at 0.80 for any
decision whose message had degraded enrichment, regardless of which tier decided
it.

**Why:** one bad file shouldn't take a whole run down, and a router shouldn't
sound confident about content it couldn't actually see. Only *successful*
enrichments are cached, so a transient failure gets retried on the next run
instead of being remembered forever.

---

### D10 — Offline replay for the demo, not a mocked router

**Decision:** `run.py demo` uses `ReplayReasoner`/`ReplayMediaEnricher` —
subclasses of the real `Reasoner`/`MediaEnricher` that inherit the real
cache-read logic unmodified and only override the on-miss fallback (raise
instead of calling a live API). It is not a separate mock implementation of the
routing logic.

**Why:** a hand-written mock router would prove the demo *harness* works, not
that the *shipped* routing logic works offline. Subclassing means the demo
exercises the identical `reason()`/`enrich_image()`/`enrich_voice()` code path
as `route`, just served from a committed cache instead of the network — and
replays voice transcription too, not just T3, so the demo needs no network
access at all, not even for the one-time faster-whisper model download.
