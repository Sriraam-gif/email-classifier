"""Regression test for the deterministic label-derivation table (classifier.map_to_labels).

No network / no API key needed. Run from the project root:
    python tests/test_mapping.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from classifier import map_to_labels  # noqa: E402

LABELS = {"junk": "AI/Junk", "info": "AI/Info", "action": "AI/Action", "review": "AI/Review"}
THRESHOLD = 0.6


def _r(category, confidence):
    return {"category": category, "confidence": confidence}


CASES = [
    (("junk", 0.9), ["AI/Junk"]),
    (("info", 0.9), ["AI/Info"]),
    (("action", 0.9), ["AI/Action"]),
    (("review", 0.95), ["AI/Review"]),      # model-flagged risky even when confident
    (("action", 0.4), ["AI/Review"]),       # low confidence overrides the category
    (("info", 0.59), ["AI/Review"]),        # boundary just under threshold
    (("info", 0.6), ["AI/Info"]),           # exactly at threshold passes through
]


def main():
    failures = 0
    for args, expected in CASES:
        got = map_to_labels(_r(*args), LABELS, THRESHOLD)
        if got != expected:
            failures += 1
            print(f"FAIL {args} -> {got} (expected {expected})")
    if failures:
        print(f"{failures} case(s) failed")
        sys.exit(1)
    print(f"All {len(CASES)} cases passed")


if __name__ == "__main__":
    main()
