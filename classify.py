"""Email Classifier — entry point.

Modes:
  python classify.py                 # incremental cycle: new mail -> classify -> label
  python classify.py --backfill 15   # classify the 15 most recent messages
  python classify.py --dry-run       # print decisions, touch nothing in Gmail or the DB
  python classify.py --learn         # detect emails you re-filed by hand -> save corrections
  python classify.py --digest        # write a markdown summary of the last 24h of decisions

Requires ANTHROPIC_API_KEY in the environment and credentials.json (see README.md).
The normal/backfill cycle injects your recorded corrections as few-shot examples.
"""
import argparse
import datetime as dt
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # 3.10 and earlier
    import tomli as tomllib

import state
from classifier import classify, map_to_labels, primary_category

# gmail_client (and the Google SDK it imports) is loaded lazily inside the functions that
# need it, so the --digest path works with only the DB present.

ROOT = Path(__file__).parent
_DIGEST_ORDER = [("action", "Action"), ("info", "Info"), ("junk", "Junk")]


def load_config():
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_rules():
    return (ROOT / "rules.md").read_text(encoding="utf-8")


# --- Phase 5: learn from manual re-labels --------------------------------------

def harvest_corrections(service, conn, labels_cfg, days):
    """Compare each recent decision's label against the message's CURRENT labels.
    A changed category means the reader re-filed it — record it as a correction."""
    import gmail_client as gmail
    id2name = gmail.labels_id_to_name(service)
    found = 0
    for dec in state.recent_decisions(conn, days):
        current_ids = gmail.message_label_ids(service, dec["msg_id"])
        if current_ids is None:  # message deleted
            continue
        current_names = [id2name[i] for i in current_ids if i in id2name]
        actual = primary_category(current_names, labels_cfg)
        predicted = primary_category(dec["applied_label"].split(", "), labels_cfg)
        if actual and predicted and actual != predicted:
            state.record_correction(
                conn, dec["msg_id"], labels_cfg[predicted], labels_cfg[actual],
                dec["subject"], dec["sender"], now_iso(),
            )
            found += 1
    return found


def load_examples(conn, labels_cfg, limit):
    """Recorded corrections -> (sender, subject, category-label-without-prefix) tuples."""
    return [
        (row["sender"], row["subject"], row["actual_label"].replace("AI/", ""))
        for row in state.recent_corrections(conn, limit)
    ]


# --- Phase 6: daily digest -----------------------------------------------------

def build_digest(conn, labels_cfg):
    rows = state.recent_decisions(conn, days=1)
    groups = {key: [] for key, _ in _DIGEST_ORDER}
    for row in rows:
        cat = primary_category(row["applied_label"].split(", "), labels_cfg)
        if cat in groups:
            groups[cat].append(row)

    today = dt.date.today().isoformat()
    lines = [f"# Inbox digest — {today}", ""]
    for key, title in _DIGEST_ORDER:
        items = groups[key]
        lines.append(f"## {title} ({len(items)})")
        if key == "action":
            for it in items:
                tags = [t for t, on in (("urgent", it["urgent"]), ("important", it["important"])) if on]
                flag = f" **[{', '.join(tags)}]**" if tags else ""
                lines.append(f"- {it['subject']}{flag} — _{it['sender']}_  \n  {it['reason']}")
        lines.append("")
    path = ROOT / f"digest-{today}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    counts = {k: len(v) for k, v in groups.items()}
    return path, counts


# --- normal/backfill cycle -----------------------------------------------------

def select_ids(service, conn, cfg, backfill):
    """Which message IDs to process, and the cursor to store afterward.
    new_cursor is None for backfill runs (the sync cursor is left untouched)."""
    import gmail_client as gmail
    if backfill:
        return gmail.list_recent_ids(service, backfill), None

    cursor = state.get_cursor(conn)
    if cursor is None:  # first ever run — seed cursor, backfill a few so it's not silent
        ids = gmail.list_recent_ids(service, cfg["classify"]["backfill_count"])
        return ids, gmail.current_history_id(service)

    ids, new_cursor = gmail.list_new_ids(service, cursor)
    if ids is None:  # historyId expired -> recover via a fresh backfill + cursor reset
        print("History cursor expired; re-seeding from recent messages.")
        ids = gmail.list_recent_ids(service, cfg["classify"]["backfill_count"])
        return ids, gmail.current_history_id(service)
    return ids, new_cursor


def run_cycle(service, conn, cfg, anthropic, args):
    import gmail_client as gmail
    labels_cfg = cfg["labels"]
    threshold = cfg["classify"]["confidence_threshold"]
    body_limit = cfg["classify"]["body_char_limit"]
    model = cfg["model"]["primary"]
    rules = read_rules()
    examples = load_examples(conn, labels_cfg, cfg["classify"]["fewshot_limit"])
    if examples:
        print(f"Using {len(examples)} learned correction(s) as few-shot examples.")

    ids, new_cursor = select_ids(service, conn, cfg, args.backfill)
    if not ids:
        print("No new messages.")
        return

    label_ids = None if args.dry_run else gmail.ensure_labels(service, list(labels_cfg.values()))

    processed = 0
    for msg_id in ids:
        if not args.backfill and not args.dry_run and state.has_seen(conn, msg_id):
            continue
        email = gmail.get_message(service, msg_id, body_limit)
        result = classify(anthropic, model, rules, email, examples)
        names = map_to_labels(result, labels_cfg, threshold)

        flags = "".join(c for c, on in (("u", result["urgent"]), ("i", result["important"])) if on) or "-"
        print(f"[{result['category']} {flags} c={result['confidence']:.2f}] "
              f"-> {', '.join(names)}  | {email['subject'][:60]}")

        if not args.dry_run:
            gmail.apply_labels(service, msg_id, [label_ids[n] for n in names])
            state.record_decision(conn, email, result, ", ".join(names), model, now_iso())
        processed += 1

    if not args.dry_run and new_cursor is not None:
        state.set_cursor(conn, new_cursor)
    print(f"Done. {processed} message(s) {'previewed' if args.dry_run else 'labeled'}.")


def main():
    ap = argparse.ArgumentParser(description="Classify new Gmail and apply AI/* labels.")
    ap.add_argument("--dry-run", action="store_true", help="Print decisions; change nothing.")
    ap.add_argument("--backfill", type=int, metavar="N",
                    help="Classify the N most recent messages (ignores the sync cursor).")
    ap.add_argument("--learn", action="store_true",
                    help="Detect emails you re-filed by hand and save them as corrections.")
    ap.add_argument("--digest", action="store_true",
                    help="Write a markdown digest of the last 24h of decisions.")
    args = ap.parse_args()

    cfg = load_config()
    conn = state.connect()

    if args.digest:  # reads the DB only — no Gmail or API call needed
        path, counts = build_digest(conn, cfg["labels"])
        print(f"Digest written to {path.name}: " +
              ", ".join(f"{k}={v}" for k, v in counts.items()))
        return

    import gmail_client as gmail
    service = gmail.get_service()

    if args.learn:
        n = harvest_corrections(service, conn, cfg["labels"], cfg["classify"]["learn_lookback_days"])
        print(f"Recorded {n} new correction(s).")
        return

    from anthropic import Anthropic  # imported lazily so --digest/--learn don't require the SDK
    run_cycle(service, conn, cfg, Anthropic(), args)


if __name__ == "__main__":
    main()
