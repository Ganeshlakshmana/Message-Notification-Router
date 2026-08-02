# Message Notification Router

This repository contains a complete implementation for the HackerRank Orchestrate challenge: routing WhatsApp messages into `notify`, `digest`, or `mute` actions.

The system is designed to make contextual and personalized routing decisions using multimodal inputs, structured metadata, and historical interaction traces. It combines deterministic safety rules, configurable reasoning logic, and challenge-aligned output formatting.

## Repository Structure

```text
.
├── AGENTS.md
├── README.md
├── problem_statement.md
├── dataset/
│   ├── business_accounts.csv
│   ├── daily_notification_summary.csv
│   ├── group_members.csv
│   ├── groups.csv
│   ├── images.csv
│   ├── message_events.csv
│   ├── message_history.csv
│   ├── messages.csv
│   ├── output.csv
│   ├── sample_messages.csv
│   ├── user_business_history.csv
│   ├── users.csv
│   ├── voice_notes.csv
│   └── media/
│       ├── audio/
│       └── images/
└── code/
    ├── ARCHITECTURE.md
    ├── DECISIONS.md
    ├── EVALUATION.md
    ├── main.py
    ├── requirements.txt
    ├── run.py
    ├── config/
    ├── docs/
    ├── eval/
    ├── prompts/
    └── router/
```

## Output Contract

The submission must produce `dataset/output.csv` with exactly one prediction row for every `message_id` in `dataset/messages.csv`.

Required columns:

- `message_id`
- `action` — one of `notify`, `digest`, or `mute`
- `message_type`
- `reason`
- `confidence`
- `evidence_message_ids`

If no relevant historical evidence exists, use `none` for `evidence_message_ids`.

## Setup

Install Python dependencies from the repository root:

```powershell
cd code
python -m pip install -r requirements.txt
```

Configure any API credentials through environment variables only. Do not commit secrets.

## Running the Solution

From the `code/` directory, run:

```powershell
cd code
python run.py route
python run.py validate
python run.py eval --tiers full --errors
python run.py explain --message-id <message_id>
python run.py demo
```

- `route` executes the full pipeline and writes `dataset/output.csv`.
- `validate` confirms the output matches the challenge contract.
- `eval --tiers full --errors` evaluates predictions and reports sample errors.
- `explain` generates a decision trace for a single message.
- `demo` runs an offline replay using cached fixtures.

## Testing

Execute the test suite from `code/`:

```powershell
pytest
```

For deterministic validation without live model access:

```powershell
python run.py eval --tiers rules
pytest -m "not live"
```

## Architecture and Design Notes

- `code/ARCHITECTURE.md` describes the routing pipeline, tiered decision flow, and safety constraints.
- `code/DECISIONS.md` captures design trade-offs and implementation rationale.
- `code/EVALUATION.md` documents metrics, calibration, and error analysis.

## Submission Checklist

- `dataset/output.csv` contains one row per `message_id`.
- Output columns are in the required order and exact format.
- Execution is reproducible from the terminal.
- No organizer-only labels or secret values are hardcoded.
- Chat transcript logging remains available via `AGENTS.md`.

## Notes for Reviewers

This repository separates evaluation data from implementation logic:

- `dataset/` contains participant-facing input files and submission output.
- `code/` contains the runnable router implementation, evaluation harness, and configuration.
- `AGENTS.md` defines the chat transcript logging protocol.

For full challenge details, see `problem_statement.md`.
