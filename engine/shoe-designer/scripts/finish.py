"""Finish a design in one run, after the customer's one Approve.

    finish.py --slug S --iteration it003 [--reason "the customer's words"] [--replace] [--no-commit]

In order, stopping at the first thing that is wrong:

1. Stop-confirm. The iteration needs a saved critique and Printful photos. When every check
   passes with a score of 8 or more, the stop is confirmed (what the board's Confirm button does).
   When it does not, --reason with the customer's own words records the exception, exactly as
   accept_stop.py does; without it the run stops and says which checks failed.
2. The left shoe is matched to the right, and the final print files are written to 04-final
   (what the board's Finalize does). --replace writes them again over earlier finals.
3. The design collection page is rebuilt (showcase/stepweave-designs.html, which git ignores).
   This always happens: the run is refused at the start, before anything changes, until the
   design's showcase.json has a name, a tagline and a starter_prompt (or "hide": true).
4. The design's README status is updated, and one commit is made for designs/<slug> only. Nothing
   is pushed: a push needs a remote and the person's say-so.

Run it only after the customer approved. It changes the repository: write the critique first.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import accept_stop
import board
import showcase
from critique import _checks, _score, stop_rule_met
from printful_http import repo_root
from template_record import design_dir, iteration_dir

# The last line of the commit message. A session passes its own line with --attribution or the
# STEPWEAVE_ATTRIBUTION environment variable; this is only the fallback, and it names no model.
ATTRIBUTION = "Co-Authored-By: Claude <noreply@anthropic.com>"
ATTRIBUTION_ENV = "STEPWEAVE_ATTRIBUTION"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise SystemExit(f"git {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def _name(root: Path, slug: str) -> str:
    brief = design_dir(root, slug) / "01-concept" / "brief.md"
    match = re.search(r"^# (.+)$", brief.read_text(encoding="utf-8"), re.M) if brief.is_file() else None
    return re.sub(r"\s+[—-]\s+brief$", "", match.group(1).strip(), flags=re.I) if match else slug


def confirm(root: Path, slug: str, iteration: str, reason: str) -> dict:
    """Record the stop: the normal confirm when the rule is met, the customer's exception when it is not."""
    folder = iteration_dir(root, slug, iteration)
    critique_path = folder / "critique.json"
    if not critique_path.is_file():
        raise SystemExit(f"{iteration} has no critique. Run measure_checks.py, look at concept-style, "
                         "write critique.json with all 7 checks and a score, then run finish.py.")
    critique = json.loads(critique_path.read_text(encoding="utf-8"))
    if stop_rule_met(critique):
        return board.confirm_stop(root, slug, iteration)
    failed = [item["id"] for item in _checks(critique) if not item["pass"]]
    if not reason.strip():
        raise SystemExit(
            f"{iteration} does not meet the stop rule (score {_score(critique):g}, failing: "
            f"{', '.join(failed) or 'none'}). If the customer approved it as it is, pass their words with --reason.")
    record = accept_stop.accept(root, slug, iteration, reason)
    board.refresh_left(root, slug, force=True)
    return record


def _readme(root: Path, slug: str, iteration: str, score) -> None:
    path = design_dir(root, slug) / "README.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else f"# {slug}\n"
    lines = [line for line in text.splitlines() if not line.startswith(("Status:", "Current best iteration:"))]
    head = lines[:1] or [f"# {slug}"]
    body = lines[1:]
    path.write_text("\n".join(head + ["", "Status: finished", f"Current best iteration: {iteration} (score {score:g})"] + body)
                    .rstrip() + "\n", encoding="utf-8", newline="\n")


def attribution_line(given: str | None = None) -> str:
    """The commit's last line: the one given, else the session's from the environment, else the fallback."""
    line = " ".join((given or os.environ.get(ATTRIBUTION_ENV) or ATTRIBUTION).split())
    if not re.fullmatch(r"[\w-]+: .+ <[^<>\s]+@[^<>\s]+>", line):
        raise SystemExit('The attribution is one line like "Co-Authored-By: Name <address>".')
    return line


def collection_ready(root: Path, slug: str) -> None:
    """Refuse the finish while the design's entry in the collection is not written."""
    gaps = showcase.entry_gaps(root, slug)
    if gaps:
        raise SystemExit(
            f"designs/{slug}/showcase.json needs {', '.join(gaps)} before the finish, so the design collection shows "
            "this shoe properly. Write it from the finished design (see tools.md): the name, a customer-facing tagline, "
            'and a starter_prompt that would give the same shoe in one go. Add "brand" when the shoe belongs to a brand.')


def finish(root: Path, slug: str, iteration: str, reason: str = "", replace: bool = False,
           commit: bool = True, attribution: str | None = None) -> dict:
    signed = attribution_line(attribution)
    collection_ready(root, slug)
    report: dict = {"slug": slug, "iteration": iteration}
    stop = confirm(root, slug, iteration, reason)
    report["stop"] = {"score": stop.get("score"), "by": stop.get("by"), "exception": stop.get("exception")}
    state = board.finalize_design(root, slug, replace=replace)
    report["final_files"] = state["files"]
    report["showcase"] = showcase.update(root, slug)
    _readme(root, slug, iteration, float(stop.get("score") or 0))
    if commit:
        folder = f"designs/{slug}"
        _git(root, "add", "--", folder)
        if not _git(root, "status", "--porcelain", "--", folder):
            report["commit"] = "nothing new to commit"
        else:
            message = (f"Finish {_name(root, slug)}: {iteration} approved"
                       f"{' with an exception' if stop.get('exception') else ''}, final print files written\n\n{signed}")
            _git(root, "commit", "-m", message, "--", folder)
            report["commit"] = _git(root, "log", "--oneline", "-1")
            report["branch"] = _git(root, "branch", "--show-current")
    report["pushed"] = False
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    parser.add_argument("--reason", default="", help="The customer's words, when the checks do not all pass.")
    parser.add_argument("--replace", action="store_true", help="Write the final files again over earlier ones.")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--attribution", help='The commit message\'s last line, e.g. "Co-Authored-By: Name <address>". '
                        f"Left out, it comes from {ATTRIBUTION_ENV}, then a fallback that names no model.")
    args = parser.parse_args(argv)
    print(json.dumps(finish(repo_root(), args.slug, args.iteration, args.reason, args.replace,
                            not args.no_commit, args.attribution), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
