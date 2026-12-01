"""Send the current print square to Printful from the designer board.

Hosts the file, requests mockup photos, and never places an order.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from PIL import Image

import agent_runs
import host_print
import mockup
from template_record import design_dir, iteration_dir


class MockupError(Exception):
    """The board mockup run stopped with a message."""


def scene_text(root: Path, slug: str, scene: dict | None = None) -> str:
    parts = [slug]
    brief = design_dir(root, slug) / "01-concept" / "brief.md"
    if brief.is_file():
        parts.append(brief.read_text(encoding="utf-8"))
    for layer in (scene or {}).get("layers") or []:
        parts.append(str(layer.get("name") or ""))
        parts.append(str(layer.get("text") or ""))
    return "\n".join(parts)


def blocked(root: Path, slug: str, scene: dict | None = None) -> str | None:
    return agent_runs.content_rule_hit(scene_text(root, slug, scene))


_SOLE = re.compile(r"\b(sole|foxing)\b", re.IGNORECASE)
_SOLE_COLOR = re.compile(
    r"\bwhite\s+(?:sole|foxing)\b|\b(?:sole|foxing)\b[^.!?\n]*\bwhite\b", re.IGNORECASE
)


def sole_hint(root: Path, slug: str) -> str:
    """Only the brief's words about the sole color. White elsewhere in the scene is not a sole."""
    brief = design_dir(root, slug) / "01-concept" / "brief.md"
    if not brief.is_file():
        return ""
    found = []
    in_sole_section = False
    for line in brief.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            in_sole_section = bool(_SOLE.search(line))
            continue
        if in_sole_section:
            found.append(line)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if _SOLE_COLOR.search(sentence):
                found.append(sentence)
    return "\n".join(found)


def blank_file(folder: Path, slug: str, iteration: str, catalog: dict, role: str) -> Path:
    """A white square so the pair mockup can run. It is not a design."""
    name = "L-blank" if role == "left_quarter" else f"{role}-blank"
    path = folder / "print" / f"{slug}_{iteration}_{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        spec = (catalog.get("placements") or {}).get(role) or {}
        width = spec.get("width_px")
        height = spec.get("height_px")
        if width is None or height is None or int(width) != int(height):
            raise MockupError(
                f"No square pixel size for {role}. Refusing to invent a blank print file."
            )
        Image.new("RGB", (int(width), int(height)), (255, 255, 255)).save(path, "PNG")
    return path


def blank_left(folder: Path, slug: str, iteration: str, catalog: dict) -> Path:
    return blank_file(folder, slug, iteration, catalog, "left_quarter")


def files_to_send(root: Path, slug: str, iteration: str, catalog: dict) -> dict[str, dict]:
    """The print file for every role the shoe needs: role -> {path, designed}.

    The right shoe's main file comes from this iteration. Any other file comes from where
    it was last saved; a right-shoe file that was never saved is started blank, with the
    shoe's default logo. A left-shoe file that was never designed is sent blank.
    """
    import board
    import profiles
    from scene import export_scene, latest_with, print_file

    product_id = int(catalog["product_id"])
    folder = iteration_dir(root, slug, iteration)
    files: dict[str, dict] = {}
    # A left shoe that is behind the right is saved again first, so the photos show a matching pair.
    board.refresh_left(root, slug, force=True)
    for index, (part, spec) in enumerate(profiles.profile(product_id)["parts"].items()):
        other = part if index else None
        for shoe in ("R", "L"):
            role = spec["guides"][shoe]["role"]
            if other is None:
                where = board.left_iteration(root, slug) if shoe == "L" else None
                path = print_file(iteration_dir(root, slug, where), slug, where, "L") if where else print_file(folder, slug, iteration, shoe)
                found = path.is_file()
            else:
                newest = latest_with(root, slug, shoe, other)
                if newest is None and shoe == "R":
                    export_scene(root, slug, iteration, board.blank_scene(root, slug, "R", part))
                    newest = iteration
                path = print_file(iteration_dir(root, slug, newest), slug, newest, shoe, other) if newest else None
                found = bool(path and path.is_file())
            if not found:
                if shoe == "R":
                    raise MockupError(f"Missing the print square {path.name}. Save the iteration first.")
                path = blank_file(folder, slug, iteration, catalog, role)
            files[role] = {"path": path, "designed": found}
    return files


def send(root: Path, slug: str, iteration: str, progress=None) -> dict:
    """Host every print file and request photos. progress(text) is optional."""

    def note(text: str) -> None:
        if progress:
            progress(text)

    scene_path = iteration_dir(root, slug, iteration) / f"{slug}_{iteration}_transforms.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8")) if scene_path.is_file() else {}
    hit = blocked(root, slug, scene)
    if hit:
        raise MockupError(
            f"The content rule blocks this design ({hit}). Change the idea before sending it to Printful."
        )
    folder = iteration_dir(root, slug, iteration)
    right = folder / "print" / f"{slug}_{iteration}_R.png"
    if not right.is_file():
        raise MockupError(f"Missing the print square {right.name}. Save the iteration first.")
    catalog = mockup._load_json(design_dir(root, slug) / "02-template" / "catalog.json")
    mockup.require_style_ids(catalog)
    roles = mockup.shoe_roles(catalog)
    files = files_to_send(root, slug, iteration, catalog)

    hosts: dict[str, dict] = {}
    urls: dict[str, str] = {}
    words = {
        "right_quarter": "the print square",
        "left_quarter": "the left shoe",
        "right_tongue": "the right tongue file",
        "left_tongue": "the left tongue file",
    }
    for role in roles:
        entry = files[role]
        what = words.get(role, role)
        if entry["designed"]:
            note("Hosting the print square…" if role == "right_quarter" else f"Hosting {what}…")
        else:
            note(f"Hosting a blank for {what} so the pair request can run…")
        hosted = host_print.host_file(entry["path"], entry["path"].name)
        hosts[role] = hosted
        if not hosted.get("url"):
            host_print.remove_hosted(hosts)
            for other in roles:
                hosts.setdefault(other, {"host": "skipped", "url": ""})
            host_print.write_all(folder / "hosts.json", hosts)
            last = (hosted.get("hosts_tried") or [{}])[-1]
            why = f" Last try, {last.get('host')}: {last.get('note') or 'the stored file came back empty'}." if last else ""
            if role == "right_quarter":
                raise MockupError(
                    "The print square could not be hosted. Printful needs a public HTTPS URL. "
                    f"The local file is {entry['path']}.{why}"
                )
            raise MockupError(f"The print file for {what} could not be hosted.{why}")
        urls[role] = hosted["url"]
    (folder / "urls.json").write_text(json.dumps(urls, indent=2), encoding="utf-8")
    host_print.write_all(folder / "hosts.json", hosts)

    note("Waiting for Printful photos…")
    try:
        saved = mockup.request_photos(root, slug, iteration, urls, sole_hint(root, slug))
    finally:
        # Printful has its own copy by now, so the public copies come down.
        if host_print.remove_hosted(hosts):
            host_print.write_all(folder / "hosts.json", hosts)
    note("Saved the photos. Printful's own URLs expire; these copies stay.")
    return {
        "iteration": iteration,
        "urls": urls,
        "saved": [str(Path(path).name) for path in saved],
        "host": hosts["right_quarter"].get("host"),
    }


class Runner:
    """One mockup job at a time, in a background thread."""

    def __init__(self, root: Path, slug: str):
        self.root = root
        self.slug = slug
        self._lock = threading.Lock()
        self._job: dict | None = None

    def busy(self) -> bool:
        with self._lock:
            return bool(self._job and self._job["status"] == "running")

    def status(self) -> dict:
        with self._lock:
            if not self._job:
                return {"status": "idle"}
            job = dict(self._job)
        job["elapsed_s"] = round((job.get("finished") or time.time()) - job["started"], 1)
        return job

    def start(self, iteration: str) -> dict:
        with self._lock:
            if self._job and self._job["status"] == "running":
                raise MockupError("A Printful mockup is already running.")
            self._job = {
                "status": "running",
                "step": "Starting…",
                "message": "",
                "iteration": iteration,
                "started": time.time(),
                "finished": None,
                "saved": [],
            }
        threading.Thread(target=self._run, args=(iteration,), daemon=True).start()
        return self.status()

    def _progress(self, text: str) -> None:
        with self._lock:
            if self._job:
                self._job["step"] = text

    def _run(self, iteration: str) -> None:
        try:
            result = send(self.root, self.slug, iteration, self._progress)
            with self._lock:
                self._job.update(
                    {
                        "status": "done",
                        "message": f"Printful photos saved for {iteration}. No order was placed.",
                        "finished": time.time(),
                        "saved": result.get("saved") or [],
                        "host": result.get("host"),
                    }
                )
        except (MockupError, SystemExit) as exc:
            with self._lock:
                if self._job:
                    self._job.update(
                        {"status": "failed", "message": str(exc), "finished": time.time()}
                    )
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                if self._job:
                    self._job.update(
                        {
                            "status": "failed",
                            "message": f"The mockup run failed: {exc}",
                            "finished": time.time(),
                        }
                    )
