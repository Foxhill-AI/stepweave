"""Record that the customer approved an iteration as it is, with checks still failing.

The stop rule wants every check to pass and a score of 8 or higher. A customer who has
seen the Printful photos may still say the shoe is finished. This writes that decision
to board/stop.json, so the Left shoe tab unlocks and finalize writes the final files.
The critique is left as it was: the failed checks stay failed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from critique import _checks, _score, stop_rule_met
from printful_http import repo_root
from template_record import design_dir, iteration_dir


def accept(root: Path, slug: str, iteration: str, reason: str) -> dict:
    reason = " ".join(reason.split())
    if not reason:
        raise SystemExit("Give the customer's own words for the approval with --reason.")
    folder = iteration_dir(root, slug, iteration)
    critique_path = folder / "critique.json"
    if not critique_path.is_file():
        raise SystemExit(f"{iteration} has no critique. Write an honest critique with all 7 checks first.")
    critique = json.loads(critique_path.read_text(encoding="utf-8"))
    if stop_rule_met(critique):
        raise SystemExit("The stop rule is met. No exception is needed; the customer confirms the stop as usual.")
    if not (folder / "mockups").is_dir() or not any((folder / "mockups").glob("*.jpg")):
        raise SystemExit(f"{iteration} has no Printful photos. The customer approves an exception from the photos.")
    failed = [item["id"] for item in _checks(critique) if not item["pass"]]
    score = _score(critique)
    parts = []
    if failed:
        parts.append("failing " + ", ".join(failed))
    if score < 8:
        parts.append(f"score {score:g}")
    record = {
        "iteration": iteration,
        "score": score,
        "confirmed": time.strftime("%Y-%m-%d %H:%M"),
        "by": "customer, in chat",
        "exception": f"Approved as it is with {' and '.join(parts)}. The customer said: {reason}",
    }
    path = design_dir(root, slug) / "board" / "stop.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    parser.add_argument("--reason", required=True, help="What the customer said, in their words.")
    args = parser.parse_args(argv)
    print(json.dumps(accept(repo_root(), args.slug, args.iteration, args.reason), indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
