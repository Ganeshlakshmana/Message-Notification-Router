"""Loads the prompt text/templates shipped under prompts/ (sibling of router/,
inside code/) so prompt wording lives in reviewable files instead of Python
string literals -- reasoner.py's SYSTEM_PROMPT, media.py's IMAGE_SYSTEM_PROMPT,
and the T3 user-dossier template all come from here.

.rstrip("\n") on load: source files are saved with a trailing newline by
convention, but the original in-code string literals had none -- stripping
normalizes that away so the loaded text is byte-identical to what used to be
hardcoded, regardless of the file's own trailing-newline convention.

The dossier template is Jinja2 (trim_blocks/lstrip_blocks so control-flow lines
contribute no stray whitespace to the rendered prompt -- every line of output
comes from either literal template text or a `{{ }}` expression, never from an
`{% %}` tag's own placement). `pyrepr` and `fmt2` exist because the template
reproduces two Python-specific formattings the dossier previously built with
f-string conversions (`!r` for optional domain/name fields, `:.2f` for evidence
scores) that Jinja has no built-in equivalent for.
"""
from __future__ import annotations

from pathlib import Path

import jinja2

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(PROMPTS_DIR)),
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=False,
    undefined=jinja2.StrictUndefined,
)
_env.filters["pyrepr"] = repr
_env.filters["fmt2"] = "{:.2f}".format

_dossier_template = _env.get_template("t3_user_dossier.j2")


def load_text(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8").rstrip("\n")


def render_dossier(*, message, recipient, business, relationship, sender, group, membership, sender_membership, features, evidence) -> str:
    return _dossier_template.render(
        message=message,
        recipient=recipient,
        business=business,
        relationship=relationship,
        sender=sender,
        group=group,
        membership=membership,
        sender_membership=sender_membership,
        features=features,
        evidence=evidence,
    )
