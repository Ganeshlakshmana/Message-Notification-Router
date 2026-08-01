# Data Contract

Audit of `dataset/` as it exists today. This is a findings document, not
implementation — no routing logic here. Regenerate by re-running the checks
described inline if the dataset changes.

## 1. Row counts

| File | Rows |
|---|---|
| `messages.csv` | **110** (needs a prediction row each) |
| `sample_messages.csv` | **30** (solved examples, format reference only) |
| `message_history.csv` | 412 |
| `message_events.csv` | 412 |
| `users.csv` | 54 |
| `groups.csv` | 23 |
| `group_members.csv` | 401 |
| `business_accounts.csv` | 110 |
| `user_business_history.csv` | 106 |
| `images.csv` | 20 |
| `voice_notes.csv` | 13 |
| `daily_notification_summary.csv` | 756 |
| `output.csv` | 110 (blank template — all value columns empty) |

## 2. Columns and join keys

**⚠️ Three separate `message_id` namespaces — do not cross them:**

- `messages.csv` → `msg_XXX` (e.g. `msg_023`). These are the rows to route.
- `message_history.csv` / `message_events.csv` → `message_XXXX` (e.g.
  `message_0107`). This is the historical evidence pool.
- `sample_messages.csv` → `sample_msg_XXX` (e.g. `sample_msg_001`). Its own
  namespace, illustrative only — never appears elsewhere.

`evidence_message_ids` in the output must reference `message_history.csv`
IDs (`message_XXXX`), **not** `messages.csv` IDs. Confirmed against
`sample_messages.csv`: every non-`none` evidence ID resolves in
`message_history.csv` and none resolve in `messages.csv`.

### `messages.csv` / `message_history.csv` (same schema)

| Column | Type / format | Notes |
|---|---|---|
| `message_id` | string | see namespace note above |
| `user_id` | string | FK → `users.csv.user_id` |
| `conversation_type` | enum: `personal`, `group`, `business` | |
| `group_id` | string, nullable (empty) | FK → `groups.csv.group_id`; populated iff `conversation_type=group` |
| `business_id` | string, nullable (empty) | FK → `business_accounts.csv.business_id`; populated iff `conversation_type=business` |
| `sender_user_id` | string, nullable (empty) | FK → `users.csv.user_id`; empty for business/system sends |
| `created_at` | `YYYY-MM-DD HH:MM` | |
| `message_text` | string, nullable (empty) | empty for voice-note messages |
| `media_type` | enum: `` (empty), `image`, `voice` | |
| `media_id` | string, nullable (empty) | FK → `images.csv.image_id` or `voice_notes.csv.voice_note_id` depending on `media_type` |
| `forwarded_count` | int | |

### `sample_messages.csv`

Same columns as above, plus the 5 output columns (`action`, `message_type`,
`reason`, `confidence`, `evidence_message_ids`) filled in. Format reference
only — see §5.

### `users.csv`

| Column | Type / format |
|---|---|
| `user_id` | string, PK |
| `do_not_disturb_window` | `HH:MM-HH:MM`, e.g. `22:00-07:00` (wraps midnight) |
| `messages_opened_30d` | int |
| `messages_replied_30d` | int |
| `notifications_dismissed_30d` | int |
| `messages_reported_30d` | int |

### `groups.csv`

| Column | Type / format |
|---|---|
| `group_id` | string, PK |
| `group_name` | string |
| `group_type` | enum, 20 observed values (`family`, `school_group`, `society`, `coworker`, `friends`, `alumni`, `sports`, `finance_help`, `investment_tips`, `real_estate`, `marketplace`, `dance_class`, `local_food`, `book_club`, `tech_community`, `extended_family`, `safety`, `caregiving`, `college_faculty`, `college_students`) |
| `member_count` | int |
| `admin_count` | int |
| `created_at` | `YYYY-MM-DD HH:MM` |
| `messages_30d` | int |

### `group_members.csv`

| Column | Type / format |
|---|---|
| `group_id` | FK → `groups.csv` |
| `user_id` | FK → `users.csv` |
| `role` | enum: `member`, `admin` |
| `joined_at` | `YYYY-MM-DD HH:MM` |
| `messages_sent_30d` | int |
| `messages_read_30d` | int |
| `replies_sent_30d` | int |
| `notifications_dismissed_30d` | int |
| `group_muted_by_user` | bool as `1`/`0` |

Composite key: (`group_id`, `user_id`). Every `messages.csv` row with a
`group_id` has a matching `(group_id, user_id)` row here — 63/63 covered.

### `business_accounts.csv`

| Column | Type / format |
|---|---|
| `business_id` | string, PK |
| `display_name` | string |
| `brand_name` | string |
| `category` | string |
| `verified` | bool as `1`/`0` |
| `official_domain` | string, nullable (5 empty) |
| `domain_used_by_sender` | string, nullable (1 empty) |
| `account_age_days` | int |
| `messages_sent_30d` | int |
| `user_reports_30d` | int |
| `domain_used_by_sender_age_days` | int |

`official_domain` vs `domain_used_by_sender` mismatch is a spoofing signal
(sender domain differs from the business's real domain).

### `user_business_history.csv` — read §3 before using this table

| Column | Type / format |
|---|---|
| `user_id` | FK → `users.csv` |
| `business_id` | FK → `business_accounts.csv` |
| `why_user_knows_account` | enum, ~90 observed values (e.g. `recent_food_order`, `active_bank_account`, `travel_promotions_opted_out`, `ignored_loan_message`) — free-form relationship descriptor |
| `last_activity_at` | `YYYY-MM-DD HH:MM` |
| `allows_promotions` | bool as `1`/`0` |
| `promotions_opted_out_at` | `YYYY-MM-DD HH:MM`, nullable (92/106 empty = never opted out) |
| `activity_count_180d` | int |
| `messages_opened_30d` | int |
| `messages_dismissed_30d` | int |
| `messages_replied_30d` | int |
| `last_reply_at` | `YYYY-MM-DD HH:MM`, nullable (42/106 empty = never replied) |

Composite key: (`user_id`, `business_id`), verified unique — no duplicate
pairs.

### `message_events.csv`

| Column | Type / format |
|---|---|
| `user_id` | FK → `users.csv` |
| `message_id` | FK → `message_history.csv` (`message_XXXX` namespace) — 412/412 resolve |
| `message_opened` | bool as `1`/`0` |
| `message_replied` | bool as `1`/`0` |
| `reaction_time_minutes` | int, nullable (134/412 empty) — empty **exactly** when `message_opened=0`; consistent, no orphan values either direction |
| `notification_dismissed` | bool as `1`/`0` |
| `muted_after_message` | bool as `1`/`0` |
| `message_reported` | bool as `1`/`0` |

### `images.csv` / `voice_notes.csv`

| Column | Type / format |
|---|---|
| `image_id` / `voice_note_id` | string, PK |
| `file_path` | relative path under `dataset/media/images/` or `dataset/media/audio/` |

### `daily_notification_summary.csv`

| Column | Type / format |
|---|---|
| `user_id` | FK → `users.csv` |
| `date` | date |
| `notifications_sent` | int |
| `notifications_dismissed` | int |

### `output.csv` (target)

`message_id, action, message_type, reason, confidence, evidence_message_ids`
— template has all 110 `message_id` rows present, other 5 columns blank.

## 3. Null semantics — read this before writing router code

CSV nulls are **all empty strings**, not absent keys — every column is
present in every row (`missing_key_count` was 0 everywhere checked).
"Empty string" is therefore the only null signal; there's no separate
sentinel to worry about.

**`user_business_history.csv` is the one place a *missing row* — not an
empty field — carries meaning.** Of the 30 `messages.csv` rows with a
`business_id`, only 19 have a matching `(user_id, business_id)` row in
`user_business_history.csv`; the other **11 have no row at all**:

```
msg_092, msg_052, msg_094, msg_108, msg_019, msg_026,
msg_085, msg_036, msg_076, msg_093, msg_041
```

Router code must treat a missing `(user_id, business_id)` lookup as
**"no known relationship" (null/unknown)**, never coerce it to
`allows_promotions=0`, `activity_count_180d=0`, etc. Zero and "no row"
mean different things here: zero means "we know them and they're
inactive"; no row means "this user has no history with this business at
all," which is a materially different (usually higher-risk, especially
for `promotion`/`scam` classification) signal.

Other nullable-by-empty-string fields, all safe to treat as plain empty:

- `messages.csv` / `message_history.csv`: `group_id`, `business_id`,
  `sender_user_id`, `message_text` (voice notes), `media_type`, `media_id`
- `business_accounts.csv`: `official_domain` (5), `domain_used_by_sender` (1)
- `user_business_history.csv`: `promotions_opted_out_at` (92 — never opted
  out), `last_reply_at` (42 — never replied)
- `message_events.csv`: `reaction_time_minutes` (134 — message never opened)

## 4. Media path verification

All paths resolve — no missing files:

- `images.csv`: 20/20 rows, `file_path` exists under `dataset/media/images/`
- `voice_notes.csv`: 13/13 rows, `file_path` exists under `dataset/media/audio/`

`media_id` references from both `messages.csv` and `message_history.csv`
resolve 100% into `images.csv`/`voice_notes.csv` by `media_type`:

| Source | media_type | rows | unresolved |
|---|---|---|---|
| `messages.csv` | image | 15 | 0 |
| `messages.csv` | voice | 8 | 0 |
| `message_history.csv` | image | 19 | 0 |
| `message_history.csv` | voice | 4 | 0 |

Note the media directories contain files not referenced by any CSV row
today (e.g. `img_009`, `img_015`, `img_017`–`019`, `img_021`, `vn_010`,
`vn_011` exist on disk with gaps in the `images.csv`/`voice_notes.csv`
listings) — harmless, just don't assume every file on disk has a CSV row.

## 5. `sample_messages.csv` style reference

- **Reason phrasing**: one plain-English sentence, present tense,
  third-person ("The sender...", "A verified business...", "The message
  is..."). States the *cause* of the decision, not just the label.
  Examples:
  - `"A trusted group admin sent a time-sensitive update that should interrupt the user."`
  - `"A verified business is sending an update that matches the user's recent order history."`
  - `"The message is promotional but matches a topic or business the user has opted into."`
- **Length**: 58–114 characters (mean 83), 10–20 words (mean 13.7). Budget
  ~1 sentence, ~15 words per reason.
- **Evidence ID count**: 1–2 IDs per non-`none` row (mean 1.11 — usually
  just one). 2/30 rows use `none`.
- **Serialization**: semicolon-separated, no spaces, no quoting, e.g.
  `message_0001;message_0042`. Literal lowercase `none` (not empty string)
  when no evidence applies. No comma- or pipe-separated rows observed.
- **`action` distribution** (sample only, not representative of the full
  110): `digest`=11, `mute`=10, `notify`=9.
- **`message_type` distribution** (sample only): `promotion`=6, `urgent`=4,
  `event`=4, `personal`=4, `scam`=4, `business_update`=3, `greeting`=2,
  `forward`=1, `spam`=1, `unknown`=1.
- **`confidence`**: observed range 0.78–0.91 in the sample (mean 0.84) —
  not a hard bound, spec says `0`–`1`, but the sample never used low
  confidence.

## 6. Other format notes

- All boolean-looking columns across every file use `1`/`0` strings, not
  `true`/`false`.
- All timestamps use `YYYY-MM-DD HH:MM` (space-separated, no seconds, no
  timezone).
- `do_not_disturb_window` is `HH:MM-HH:MM` and may wrap midnight (e.g.
  `22:00-07:00`).
- `conversation_type` ∈ {`personal`, `group`, `business`}; `media_type` ∈
  {``, `image`, `voice`}.
- No orphaned foreign keys found anywhere: every `messages.csv.user_id`,
  `group_id`, `business_id`, `sender_user_id` resolves into its reference
  table.
