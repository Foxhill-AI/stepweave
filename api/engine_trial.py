"""Engine trial (stage 1 of the StepWeave port plan). NOT a product feature; never merge to master.

Answers one question: can one real shoe-designer engine step run as a Python function on Vercel?
It copies the engine and a small test shoe (a repeating tile on a slip-on) into /tmp, runs the same
`run_design.py --rebuild` the command line runs, and answers with what it measured: the Python version,
the time each part took, the disk it used, and what the build wrote. It calls no outside service.

It answers only on a preview or development deployment, and only to GET /api/engine_trial.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import platform
import shutil
import sys
import tempfile
import time
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # the deployment's project root
ENGINE = HERE / "engine" / "shoe-designer"
FIXTURE = HERE / "engine" / "fixtures" / "tile-slip-on-test"
SLUG = "tile-slip-on-test"


def _size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def run_trial() -> dict:
    report: dict = {"python": sys.version, "platform": platform.platform(), "vercel_env": os.environ.get("VERCEL_ENV"),
                    "region": os.environ.get("VERCEL_REGION")}
    started = time.time()

    # The engine finds its repository from its own place (four folders up from scripts/) and writes under designs/.
    # The deployment is read-only, so the engine and the shoe go to /tmp, laid out as the repository is.
    # One root per instance: Python keeps the engine's modules loaded between calls on a warm instance, and they
    # remember where they were loaded from. The shoe's folder is laid fresh on every call.
    root = Path(tempfile.gettempdir()) / "stepweave-root"
    skill = root / ".cursor" / "skills" / "shoe-designer"
    report["warm"] = skill.is_dir()
    if not report["warm"]:
        shutil.copytree(ENGINE, skill)
    shutil.rmtree(root / "designs" / SLUG, ignore_errors=True)
    shutil.copytree(FIXTURE, root / "designs" / SLUG)
    report["copy_s"] = round(time.time() - started, 2)
    report["engine_mb"] = round(_size(skill) / 1e6, 1)

    t = time.time()
    if str(skill / "scripts") not in sys.path:
        sys.path.insert(0, str(skill / "scripts"))
    import numpy  # noqa: F401  (measured as part of the import time)
    import PIL
    import run_design
    report["import_s"] = round(time.time() - t, 2)
    report["pillow"] = PIL.__version__

    t = time.time()
    out = io.StringIO()
    exit_value = None
    with contextlib.redirect_stdout(out):
        try:
            run_design.main(["--slug", SLUG, "--rebuild"])
        except SystemExit as exc:
            exit_value = exc.code if not isinstance(exc.code, int) else exc.code
    report["build_s"] = round(time.time() - t, 2)
    report["build_exit"] = exit_value
    text = out.getvalue()
    try:
        report["run"] = {key: value for key, value in json.loads(text[text.index("{"):]).items() if key != "log"}
    except (ValueError, json.JSONDecodeError):
        report["run_output_tail"] = text[-3000:]

    iterations = sorted((root / "designs" / SLUG / "03-iterations").glob("it*"))
    if iterations:
        newest = iterations[-1]
        report["iteration"] = newest.name
        report["written_mb"] = round(_size(newest) / 1e6, 1)
        report["files"] = sorted(item.relative_to(newest).as_posix() for item in newest.rglob("*") if item.is_file())
        measured = newest / "measured.json"
        if measured.is_file():
            report["measured_failed"] = json.loads(measured.read_text(encoding="utf-8")).get("failed")
        sheet = newest / "sheet-build.jpg"
        if sheet.is_file():
            from PIL import Image

            with Image.open(sheet) as picture:
                picture.thumbnail((900, 900))
                buffer = io.BytesIO()
                picture.convert("RGB").save(buffer, "JPEG", quality=70)
            report["sheet_build_jpeg_base64"] = base64.b64encode(buffer.getvalue()).decode("ascii")

    usage = shutil.disk_usage(tempfile.gettempdir())
    report["tmp_free_mb"] = round(usage.free / 1e6)
    report["tmp_total_mb"] = round(usage.total / 1e6)
    try:
        import resource  # Linux only; the local test on Windows has none

        report["peak_memory_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    except ImportError:
        report["peak_memory_mb"] = None
    report["total_s"] = round(time.time() - started, 2)
    shutil.rmtree(root / "designs" / SLUG, ignore_errors=True)
    return report


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (the runtime's name)
        if os.environ.get("VERCEL_ENV") == "production":
            self.send_response(404)
            self.end_headers()
            return
        try:
            body, status = run_trial(), 200
        except Exception:  # noqa: BLE001 (the trial reports every failure as its answer)
            body, status = {"error": traceback.format_exc()[-4000:], "python": sys.version}, 500
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
