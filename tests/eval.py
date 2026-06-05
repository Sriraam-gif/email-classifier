"""Evaluation harness — measures classifier accuracy against a hand-labeled golden set.

Run before/after any change to rules.md or the prompt. Needs ANTHROPIC_API_KEY (it calls
the API once per golden example) but NOT Gmail.

    python tests/eval.py

golden.jsonl: one JSON object per line with
    {from, to, cc, list_unsubscribe?, subject, body, expected}
where `expected` is a category key: junk | info | action.
Replace the starter examples with ~30-50 of your own real emails for a meaningful signal.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from anthropic import Anthropic  # noqa: E402
from classifier import classify, map_to_labels, primary_category  # noqa: E402

CATEGORIES = ["action", "info", "junk"]


def load_config():
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def to_email(rec):
    """Golden record -> the dict shape classifier._email_block expects."""
    body = rec.get("body", "")
    return {
        "id": "", "thread_id": "",
        "from": rec.get("from", ""), "to": rec.get("to", ""), "cc": rec.get("cc", ""),
        "list_unsubscribe": rec.get("list_unsubscribe", ""),
        "subject": rec.get("subject", "(no subject)"),
        "body": body, "snippet": body[:120],
    }


def main():
    cfg = load_config()
    labels_cfg = cfg["labels"]
    threshold = cfg["classify"]["confidence_threshold"]
    model = cfg["model"]["primary"]
    rules = (ROOT / "rules.md").read_text(encoding="utf-8")
    client = Anthropic()

    golden = [json.loads(line) for line in
              (ROOT / "tests" / "golden.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if not golden:
        print("golden.jsonl is empty — add labeled examples first.")
        return

    # confusion[expected][predicted] counts; predicted "review" = low confidence / no category.
    cols = CATEGORIES + ["review"]
    confusion = {e: {p: 0 for p in cols} for e in CATEGORIES}
    correct = 0

    for rec in golden:
        expected = rec["expected"]
        result = classify(client, model, rules, to_email(rec))
        predicted = primary_category(map_to_labels(result, labels_cfg, threshold), labels_cfg) or "review"
        confusion.setdefault(expected, {p: 0 for p in cols})[predicted] += 1
        if predicted == expected:
            correct += 1
        mark = "OK  " if predicted == expected else "MISS"
        print(f"{mark} exp={expected:8} got={predicted:8} | {rec.get('subject','')[:50]}")

    n = len(golden)
    print(f"\nAccuracy: {correct}/{n} = {correct / n:.0%}\n")

    # Confusion matrix.
    print("Confusion (rows=expected, cols=predicted):")
    print("            " + "".join(f"{p:>10}" for p in cols))
    for e in CATEGORIES:
        print(f"{e:>10}  " + "".join(f"{confusion[e][p]:>10}" for p in cols))

    # Per-category precision / recall.
    print("\nPer-category precision / recall:")
    for c in CATEGORIES:
        tp = confusion[c][c]
        fn = sum(confusion[c][p] for p in cols) - tp
        fp = sum(confusion[e][c] for e in CATEGORIES) - tp
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec_ = tp / (tp + fn) if tp + fn else 0.0
        print(f"  {c:8}  precision={prec:.0%}  recall={rec_:.0%}")


if __name__ == "__main__":
    main()
