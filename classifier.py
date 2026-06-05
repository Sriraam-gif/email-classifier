"""Claude-based email classifier (single category + urgency/importance metadata).

Forces structured output via a tool schema (no text parsing). The system prompt carries
your rules.md and is prompt-cached, so repeat calls within ~5 min are cheap.
"""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from anthropic import Anthropic

_SYSTEM_INSTRUCTIONS = """You triage a person's Gmail inbox. For each email, decide ONE \
category and return your answer ONLY by calling the classify_email tool.

CATEGORY (this becomes the label that gets applied):
  junk   = no useful value (promotions, marketing, cold sales, spam, bulk noise)
  info   = useful to read, but no action is needed from the reader
  action = the reader needs to DO something (reply, decide, pay, attend, follow up)
  review = you are genuinely uncertain, OR the email is risky (possible phishing, an \
account/security alert, money movement, anything legal) and a human should look before filing

Also report two internal metadata flags. They do NOT change the category — they just describe it:
  urgent    = time-sensitive (a near-term deadline or a fast-moving situation)
  important = high-stakes / consequential to the reader

Weigh these signals: sender identity & relationship; whether the reader is in To vs only Cc; \
explicit asks/deadlines/questions; automated markers (no-reply addresses, List-Unsubscribe, \
bulk footers lean info/junk); and the reader's own rules below. Urgency WORDS alone never \
force action — weigh who sent it and whether it is genuinely the reader's responsibility. When \
torn between action and info, prefer action. Set confidence in [0,1]; use < 0.6 when genuinely unsure.

The reader's personal triage rules (authoritative — follow them over your defaults):
---
{rules}
---"""

CLASSIFY_TOOL = {
    "name": "classify_email",
    "description": "Record the triage classification of one email.",
    "input_schema": {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": ["junk", "info", "action", "review"]},
            "urgent": {"type": "boolean"},
            "important": {"type": "boolean"},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string", "description": "One sentence."},
        },
        "required": ["category", "urgent", "important", "confidence", "reason"],
    },
}


def _email_block(email):
    return (
        f"From: {email['from']}\n"
        f"To: {email['to']}\n"
        f"Cc: {email['cc']}\n"
        f"List-Unsubscribe present: {'yes' if email['list_unsubscribe'] else 'no'}\n"
        f"Subject: {email['subject']}\n\n"
        f"{email['body'] or email['snippet']}"
    )


def _examples_block(examples):
    """Render past corrections as a few-shot preamble. `examples` is a list of
    (sender, subject, category) tuples — how the reader actually re-filed mail."""
    if not examples:
        return ""
    lines = "\n".join(
        f"- From {sender}, \"{subject}\" -> {category}"
        for sender, subject, category in examples
    )
    return (
        "The reader previously re-filed these emails by hand. Treat them as ground "
        "truth for their preferences:\n" + lines + "\n\n---\n\n"
    )


def classify(client: "Anthropic", model, rules_text, email, examples=None):
    """Return the validated classification dict for one email.

    `examples` (optional) is few-shot correction data; injected into the user turn so the
    cached system prompt is unaffected.
    """
    user_content = _examples_block(examples) + _email_block(email)
    resp = client.messages.create(
        model=model,
        max_tokens=400,
        system=[{
            "type": "text",
            "text": _SYSTEM_INSTRUCTIONS.format(rules=rules_text),
            "cache_control": {"type": "ephemeral"},
        }],
        tools=[CLASSIFY_TOOL],
        tool_choice={"type": "tool", "name": "classify_email"},
        messages=[{"role": "user", "content": user_content}],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    raise RuntimeError("Model did not return a classify_email tool call")


def map_to_labels(result, labels, threshold):
    """Derive the single Gmail label name from the classification (deterministic, in code).

    Low confidence OR an explicit category=review both route to the Review tray.
    """
    if result["confidence"] < threshold or result["category"] == "review":
        return [labels["review"]]
    return [labels[result["category"]]]


# The real categories. "review" is a tray (uncertain/risky), not a category, so a message
# tagged only AI/Review has no category for correction purposes.
_CATEGORY_KEYS = ("action", "info", "junk")


def primary_category(label_names, labels):
    """Reduce a set of label names to a single category key (or None).

    `labels` is the config name->? map; we only need its values. Returns e.g. "action".
    """
    name_to_key = {labels[k]: k for k in _CATEGORY_KEYS}
    present = {name_to_key[n] for n in label_names if n in name_to_key}
    for key in _CATEGORY_KEYS:
        if key in present:
            return key
    return None
