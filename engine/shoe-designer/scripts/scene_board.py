"""Local designer board for the shared right- and left-shoe scenes."""

from __future__ import annotations

import argparse
import hmac
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from PIL import Image

import agent_runs
import board
import board_mockup
import intake
from printful_http import repo_root
import profiles
import showcase
from scene import _product_id, lettering_fit, move_layer, print_file, render_print
from template_record import ITERATION, catalog_print, design_dir, iteration_dir, product_id_of, role_for, safe_masks

SKILL_DIR = Path(__file__).resolve().parents[1]
PAGE = SKILL_DIR / "editor" / "board.html"
MAX_POST_BYTES = 2_000_000
MAX_UPLOAD_BYTES = 12_000_000


def _scene_folder(root: Path, slug: str, iteration: str) -> Path:
    return iteration_dir(root, slug, iteration)


def current_iteration(root: Path, slug: str, fallback: str) -> str:
    """Use the iteration named for this design, when that scene exists."""
    path = design_dir(root, slug) / "current-iteration.txt"
    if not path.is_file():
        return fallback
    name = path.read_text(encoding="utf-8").strip()
    if not ITERATION.fullmatch(name):
        return fallback
    folder = iteration_dir(root, slug, name)
    if not (folder / f"{slug}_{name}_transforms.json").is_file():
        return fallback
    return name


class SceneHandler(BaseHTTPRequestHandler):
    token = ""
    root: Path
    slug: str
    iteration: str
    runner: agent_runs.Runner
    mockup: board_mockup.Runner

    def log_message(self, fmt: str, *args) -> None:
        print(f"Designer board {self.address_string()} {fmt % args}")

    def _active_iteration(self) -> str:
        return current_iteration(self.root, self.slug, self.iteration)

    def _design(self) -> Path:
        return design_dir(self.root, self.slug)

    def _relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def _draft(self) -> dict:
        shoe = board.active_shoe(self.root, self.slug)
        part = board.active_part(self.root, self.slug)
        return board.load_draft(self.root, self.slug, self._active_iteration(), shoe, part)

    def _palette(self) -> dict:
        return board.text_palette(self.root, self.slug)

    def _zone(self, scene: dict, spot: str):
        return board.logo_zone(self.root, self.slug, scene.get("shoe", "R"), spot, int(scene["print_px"]))

    def _logo_file(self) -> str | None:
        """The customer's logo as a path under the repo, or None when the wordmark is used."""
        path = intake.logo_file(self.root, self.slug)
        return None if path is None else self._relative(path)

    def _same_origin(self) -> bool:
        """A page on another site may not post to the board.

        The board's own page carries a token only it was given, so it is known whatever
        Origin its browser sends. An embedded preview pane, for one, sends "null".
        """
        token = self.headers.get("X-Board-Token") or ""
        if self.token and hmac.compare_digest(token, self.token):
            return True
        origin = self.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None
        return urlparse(origin).netloc == self.headers.get("Host")

    def _upload_logo(self, length: int) -> None:
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self._json(413, {"error": "A logo file must be under 12 MB."})
            return
        raw = self.rfile.read(length)
        if self.runner.busy() or self.mockup.busy():
            self._json(409, {"error": "The board is busy. Add the logo when it is done."})
            return
        try:
            name = Path(unquote(self.headers.get("X-Filename") or "logo")).name
            entry = intake.add_logo(self.root, self.slug, intake.open_picture(BytesIO(raw)), name)
            self._json(200, {"logo": entry, "logo_file": self._logo_file()})
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})

    def _logo_spots(self, scene: dict) -> dict:
        spots = {}
        for spot, spec in profiles.logo_spots(_product_id(scene), scene.get("part")).items():
            entry = {key: spec[key] for key in ("name", "label", "hint", "short", "turn")}
            try:
                self._zone(scene, spot)
                entry["ready"] = True
            except SystemExit as exc:
                entry.update(ready=False, why=str(exc))
            spots[spot] = entry
        return spots

    def _lettering_fit(self, scene: dict) -> dict:
        """For each lettering layer: the room its wording needs and the room it has."""
        product_id = _product_id(scene)
        part = scene.get("part") or profiles.main_part(product_id)
        if not profiles.part(product_id, part)["lettering_piece"]:
            return {}
        return {
            layer["name"]: lettering_fit(scene, layer["name"])
            for layer in scene["layers"]
            if layer.get("kind") == "text" and layer.get("text")
        }

    def _state(self) -> dict:
        draft = self._draft()
        iteration = draft["based_on"]
        scene = draft["scene"]
        critique_path = iteration_dir(self.root, self.slug, iteration) / "critique.json"
        score = None
        if critique_path.is_file():
            score = json.loads(critique_path.read_text(encoding="utf-8")).get("score")
        concept = board.concept_image(self.root, self.slug)
        photos = board.latest_photos(self.root, self.slug)
        if photos:
            folder = iteration_dir(self.root, self.slug, photos["iteration"]) / "mockups"
            for item in photos["photos"]:
                item["url"] = "/d/" + self.slug + "/api/photo?path=" + self._relative(folder / item["file"])
        unlocked = board.left_unlocked(self.root, self.slug)
        product_id = _product_id(scene)
        shoe_profile = profiles.profile(product_id)
        part = scene.get("part") or profiles.main_part(product_id)
        return {
            "slug": self.slug,
            "designs": design_list(self.root),
            "style": shoe_profile["style"],
            "cut": shoe_profile["cut"],
            "shoe_title": shoe_profile["title"],
            "product_id": product_id,
            "part": part,
            "main_part": profiles.main_part(product_id),
            "parts": [
                {"name": name, "title": spec["title"], "lettering": bool(spec["lettering_piece"])}
                for name, spec in shoe_profile["parts"].items()
            ],
            "shoe": scene.get("shoe", "R"),
            "left_unlocked": unlocked,
            "based_on": iteration,
            "scene": scene,
            "original": draft["original"],
            "changed": board.changed_layers(draft),
            "score": score,
            "palette": self._palette(),
            "fonts": board.text_fonts(self.root, self.slug),
            "logo_spots": self._logo_spots(scene),
            "lettering_fit": self._lettering_fit(scene),
            "logo_file": self._logo_file(),
            "inspiration": [
                {"file": path.name, "url": "/d/" + self.slug + "/api/photo?path=" + self._relative(path)}
                for path in intake.inspiration_files(self.root, self.slug)
            ],
            "marks": board.template_marks(self.root, self.slug, scene.get("shoe", "R"), part),
            "concept": (
                {"file": concept.name, "url": "/d/" + self.slug + "/api/photo?path=" + self._relative(concept)}
                if concept is not None
                else None
            ),
            "photos": photos or None,
            "photo_note": board.photo_note(
                photos, iteration, board.changed_layers(draft), board.saved_time(self.root, self.slug, draft)
            ),
            "finish_anyway": (
                board.finish_offer(self.root, self.slug, self._active_iteration())
                if scene.get("shoe", "R") == "R"
                else None
            ),
            "image_tool": agent_runs.image_tool(),
            "preview_px": board.PREVIEW_PX,
            "stop_confirmed": board.stop_record(self.root, self.slug),
            "score_card": (
                board.score_card(self.root, self.slug, self._active_iteration())
                if scene.get("shoe", "R") == "R"
                else None
            ),
            "final": board.final_state(self.root, self.slug),
            "mockup": self.mockup.status(),
        }

    def _send(self, status: int, content_type: str, body: bytes, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

    def _png(self, image: Image.Image) -> None:
        buffer = BytesIO()
        image.save(buffer, "PNG")
        self._send(200, "image/png", buffer.getvalue())

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        path = url.path
        query = parse_qs(url.query)
        try:
            if path == "/":
                page = (
                    PAGE.read_text(encoding="utf-8")
                    .replace("__BOARD_TOKEN__", self.token)
                    .replace("__BOARD_BASE__", "/d/" + self.slug)
                )
                self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
                return
            if path == "/api/state":
                self._json(200, self._state())
                return
            if path == "/api/scene":
                draft = self._draft()
                self._json(200, dict(draft["scene"], iteration=draft["based_on"]))
                return
            if path == "/api/layer.png":
                name = (query.get("name") or [""])[0]
                body, box, center = board.layer_preview(self._draft()["scene"], name)
                self._send(
                    200,
                    "image/png",
                    body,
                    {"X-Box": json.dumps(box), "X-Center": json.dumps(center)},
                )
                return
            if path == "/api/overlay.png":
                kind = (query.get("kind") or [""])[0]
                scene = self._draft()["scene"]
                if kind.startswith("zone-"):
                    body = board.zone_overlay(self._zone(scene, kind[len("zone-"):]))
                else:
                    body = board.template_overlay(
                        scene.get("shoe", "R"),
                        kind,
                        _product_id(scene),
                        scene.get("part"),
                    )
                self._send(200, "image/png", body)
                return
            if path == "/api/contrast":
                name = (query.get("name") or [""])[0]
                self._json(200, {"background": board.text_background(self._draft()["scene"], name)})
                return
            if path == "/api/font":
                font_id = (query.get("id") or [""])[0]
                fonts = board.text_fonts(self.root, self.slug)
                file = board.font_file(self.root, font_id, fonts)
                self._send(200, "font/ttf", file.read_bytes())
                return
            if path == "/api/photo":
                raw = (query.get("path") or [""])[0]
                target = (self.root / raw).resolve()
                design = self._design().resolve()
                if design not in target.parents or not target.is_file():
                    self._send(404, "text/plain; charset=utf-8", b"Not found")
                    return
                kind = "image/jpeg" if target.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
                self._send(200, kind, target.read_bytes())
                return
            if path == "/api/agent":
                self._json(200, self.runner.models(refresh=bool(query.get("refresh"))))
                return
            if path == "/api/run":
                self._json(200, self.runner.status())
                return
            if path == "/api/mockup":
                self._json(200, self.mockup.status())
                return
            if path == "/api/preview.png":
                image = render_print(self._draft()["scene"])
                size = board.PREVIEW_PX
                self._png(image.resize((size, size), Image.Resampling.LANCZOS).convert("RGB"))
                return
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})
            return
        self._send(404, "text/plain; charset=utf-8", b"Not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        if not self._same_origin():
            self._json(403, {"error": "The designer board only takes requests from its own page."})
            return
        if path == "/api/logo/upload":
            self._upload_logo(length)
            return
        if length > MAX_POST_BYTES:
            self._json(413, {"error": "That request is too large for the designer board."})
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "The request was not JSON."})
            return
        if path.startswith("/api/run"):
            if self.mockup.busy() and path != "/api/run/stop":
                self._json(409, {"error": "Printful is making photos. Wait for them to finish."})
                return
            self._run_post(path, body)
            return
        if path == "/api/mockup":
            self._mockup_post()
            return
        if path == "/api/shoe":
            try:
                board.set_active_shoe(self.root, self.slug, str(body.get("shoe") or ""))
                self._json(200, self._state())
            except SystemExit as exc:
                self._json(400, {"error": str(exc)})
            return
        if path == "/api/part":
            try:
                board.set_active_part(self.root, self.slug, str(body.get("part") or ""))
                self._json(200, self._state())
            except SystemExit as exc:
                self._json(400, {"error": str(exc)})
            return
        if self.runner.busy():
            self._json(409, {"error": "The AI is working on this design. Wait for it, or stop the run."})
            return
        if self.mockup.busy():
            self._json(409, {"error": "Printful is making photos. Wait for them to finish."})
            return
        if path in {"/api/score", "/api/stop", "/api/finalize"}:
            self._finish_post(path, body)
            return
        try:
            draft = self._draft()
            name = str(body.get("name") or "")
            notes: list[str] = []
            if path == "/api/layer":
                changes = body.get("changes") or {}
                if not isinstance(changes, dict):
                    raise SystemExit("Changes must be an object.")
                board.update_layer(
                    draft,
                    name,
                    changes,
                    self._palette(),
                    board.text_fonts(self.root, self.slug),
                    lambda spot: self._zone(draft["scene"], spot),
                    notes,
                )
            elif path == "/api/logo":
                spot = str(body.get("placement") or "")
                board.add_logo(draft, spot, self._zone(draft["scene"], spot), self._logo_file())
            elif path == "/api/logo/remove":
                board.remove_logo(draft, name)
            elif path == "/api/reset":
                board.reset_layer(draft, name)
            elif path == "/api/draft":
                board.replace_scene(draft, body.get("scene"))
            elif path == "/api/move":
                move_layer(
                    draft["scene"],
                    name,
                    dx_mm=float(body.get("dx_mm") or 0),
                    dy_mm=float(body.get("dy_mm") or 0),
                )
            elif path == "/api/export":
                saved = board.save_iteration(self.root, self.slug, draft)
                shoe = draft["scene"].get("shoe", "R")
                other = board._other_part(_product_id(draft["scene"]), draft["scene"].get("part"))
                printed = print_file(iteration_dir(self.root, self.slug, saved), self.slug, saved, shoe, other)
                self._json(200, {"iteration": saved, "shoe": shoe, "part": other, "print": self._relative(printed)})
                return
            else:
                self._json(404, {"error": "Not found"})
                return
            board.save_draft(self.root, self.slug, draft)
            self._json(
                200,
                {
                    "scene": draft["scene"],
                    "changed": board.changed_layers(draft),
                    "lettering_fit": self._lettering_fit(draft["scene"]),
                    **({"notice": " ".join(notes)} if notes else {}),
                    "photo_note": board.photo_note(
                        board.latest_photos(self.root, self.slug),
                        draft["based_on"],
                        board.changed_layers(draft),
                        board.saved_time(self.root, self.slug, draft),
                    ),
                },
            )
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})

    def _finish_post(self, path: str, body: dict) -> None:
        """Score the right shoe, confirm it is finished, or write the final files. No AI is involved."""
        try:
            board.save_all(self.root, self.slug, self._active_iteration())
            if path == "/api/finalize":
                board.finalize_design(self.root, self.slug, bool(body.get("replace")))
                try:      # every finish updates the design collection; a page that cannot be built never undoes the files
                    showcase.update(self.root, self.slug)
                except SystemExit:
                    pass
            elif board.active_shoe(self.root, self.slug) != "R":
                raise SystemExit("Score and finish the right shoe from the Right shoe tab.")
            elif path == "/api/score":
                board.self_score(
                    self.root, self.slug, self._active_iteration(), body.get("score"), body.get("checks")
                )
            else:
                board.confirm_stop(self.root, self.slug, self._active_iteration())
            self._json(200, self._state())
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})

    def _ready_iteration(self) -> tuple[str, str]:
        """Save unsaved board edits first, so the AI judges what the user sees."""
        draft = self._draft()
        iteration = draft["based_on"]
        shoe = draft["scene"].get("shoe", "R")
        other = board._other_part(_product_id(draft["scene"]), draft["scene"].get("part"))
        printed = print_file(iteration_dir(self.root, self.slug, iteration), self.slug, iteration, shoe, other)
        if other:
            # A file such as the tongue is saved beside the main one. The run still works on the main iteration.
            note = ""
            if board.changed_layers(draft) or not printed.is_file():
                saved = board.save_iteration(self.root, self.slug, draft)
                note = f"Saved your {other} edits in {saved} first."
            return self._active_iteration(), note
        if board.changed_layers(draft) or not printed.is_file():
            saved = board.save_iteration(self.root, self.slug, draft)
            return saved, f"Saved your board edits as {saved} first."
        return iteration, ""

    def _run_post(self, path: str, body: dict) -> None:
        runner = self.runner
        try:
            model = str(body.get("model") or "")
            if path in {"/api/run", "/api/run/redraw"} and board.active_shoe(self.root, self.slug) == "L":
                raise agent_runs.RunError(
                    "AI runs stay on the right shoe. Edit the left shoe on the board, then Save iteration."
                )
            if path in {"/api/run", "/api/run/redraw"} and self._draft()["scene"].get("part"):
                raise agent_runs.RunError(
                    "AI runs work on the shoe's main print file. Edit this file on the board, then Save iteration."
                )
            if path == "/api/run":
                if runner.busy():
                    raise agent_runs.RunError("An AI run is already going.")
                runner._label(model)
                iteration, saved = self._ready_iteration()
                status = runner.start_rounds(str(body.get("mode") or ""), model, iteration)
                status["saved"] = saved
            elif path == "/api/run/redraw":
                if runner.busy():
                    raise agent_runs.RunError("An AI run is already going.")
                draft = self._draft()
                name = str(body.get("name") or "")
                layer = next((item for item in draft["scene"]["layers"] if item["name"] == name), None)
                if layer is None:
                    raise agent_runs.RunError(f"The draft has no layer named {name}.")
                idea = " ".join(str(body.get("idea") or "").split())[:300]
                status = runner.start_redraw(model, draft["based_on"], layer, idea)
            elif path == "/api/run/ask":
                # A typed request works on whichever shoe and print file is open. Its edits go to the draft.
                if runner.busy():
                    raise agent_runs.RunError("An AI run is already going.")
                runner._label(model)
                status = runner.start_ask(
                    model,
                    self._active_iteration(),
                    board.active_shoe(self.root, self.slug),
                    board.active_part(self.root, self.slug),
                    str(body.get("text") or ""),
                )
            elif path == "/api/run/prompt":
                status = runner.answer_prompt(bool(body.get("send")), str(body.get("prompt") or "")[:4000])
            elif path == "/api/run/accept":
                # The customer finishes the right shoe with checks still failing.
                if board.active_shoe(self.root, self.slug) != "R":
                    raise agent_runs.RunError("Finish the right shoe from the Right shoe tab.")
                record = runner.accept_anyway(self._active_iteration(), str(body.get("reason") or "")[:600])
                status = runner.status()
                status["accepted"] = record
            elif path == "/api/run/stop":
                status = runner.stop()
            elif path == "/api/run/apply":
                status = runner.decide(body.get("decisions") or {})
            elif path == "/api/run/confirm":
                status = runner.confirm(bool(body.get("stop")))
            else:
                self._json(404, {"error": "Not found"})
                return
            self._json(200, status)
        except agent_runs.RunError as exc:
            self._json(400, {"error": str(exc)})
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})

    def _mockup_post(self) -> None:
        try:
            if self.runner.busy():
                self._json(409, {"error": "The AI is working on this design. Wait for it, or stop the run."})
                return
            if self.mockup.busy():
                self._json(409, {"error": "A Printful mockup is already running."})
                return
            hit = board_mockup.blocked(self.root, self.slug, self._draft()["scene"])
            if hit:
                raise board_mockup.MockupError(
                    f"The content rule blocks this design ({hit}). Change the idea before sending it to Printful."
                )
            iteration, notes = board.save_all(self.root, self.slug, self._active_iteration())
            saved = ("Saved " + ", ".join(notes) + " first.") if notes else ""
            status = self.mockup.start(iteration)
            status["saved"] = saved
            self._json(200, status)
        except board_mockup.MockupError as exc:
            self._json(400, {"error": str(exc)})
        except SystemExit as exc:
            self._json(400, {"error": str(exc)})


def design_list(root: Path) -> list[dict]:
    """Every design the board can open: its folder name and its title."""
    found = []
    folder = root / "designs"
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if not path.is_dir() or not (path / "02-template" / "template-record.json").is_file():
            continue
        if not (path / "current-iteration.txt").is_file() and not (path / "03-iterations").is_dir():
            continue
        name = path.name
        brief = path / "01-concept" / "brief.md"
        if brief.is_file():
            first = brief.read_text(encoding="utf-8").splitlines()[:1]
            if first and first[0].startswith("# "):
                name = first[0][2:].removeprefix("Brief: ").split(" — ")[0].strip() or name
        found.append({"slug": path.name, "name": name})
    return found


class HubHandler(SceneHandler):
    """One board for every design. `/d/<slug>/...` is that design's board; a bare path is the first design.

    Each design keeps its own AI runner and Printful runner, so a run on one design never blocks another.
    """

    def _pick(self) -> bool:
        """Point this request at the design its path names. False when the answer is already sent."""
        path = urlparse(self.path)
        parts = path.path.split("/")
        if len(parts) >= 3 and parts[1] == "d":
            slug = unquote(parts[2])
            rest = "/" + "/".join(parts[3:])
            self.path = rest + ("?" + path.query if path.query else "")
        else:
            slug = self.server.first_slug  # type: ignore[attr-defined]
        try:
            state = self.server.design(slug)  # type: ignore[attr-defined]
        except SystemExit as exc:
            self._json(404, {"error": str(exc)})
            return False
        self.slug, self.iteration = slug, state["iteration"]
        self.runner, self.mockup = state["runner"], state["mockup"]
        return True

    def do_GET(self) -> None:  # noqa: N802
        if urlparse(self.path).path == "/hub.json":
            self._json(200, {"stepweave_board": True, "designs": [item["slug"] for item in design_list(self.root)]})
            return
        if urlparse(self.path).path == "/":
            self.send_response(302)
            self.send_header("Location", "/d/" + self.server.first_slug + "/")  # type: ignore[attr-defined]
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self._pick():
            super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if self._pick():
            super().do_POST()


class BoardServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second server share a port that is already taken.
    allow_reuse_address = False
    daemon_threads = True
    root: Path
    first_slug: str
    default_iteration: str
    _designs: dict

    def design(self, slug: str) -> dict:
        """The runners and first iteration for one design, made when it is first opened."""
        if slug not in self._designs:
            if not any(item["slug"] == slug for item in design_list(self.root)) and slug != self.first_slug:
                raise SystemExit(f"There is no design named {slug}.")
            iteration = self.default_iteration if slug == self.first_slug else "it001"
            self._designs[slug] = {
                "iteration": iteration,
                "runner": agent_runs.Runner(self.root, slug),
                "mockup": board_mockup.Runner(self.root, slug),
            }
            if slug != self.first_slug:
                # Reading a guide takes seconds. Start now so the design's tabs are ready when it is opened.
                threading.Thread(target=warm, args=(self.root, slug), daemon=True).start()
        return self._designs[slug]


def warm(root: Path, slug: str) -> None:
    """Read every print file's guide once, so the first click on a tab does not wait for it.

    Measuring a guide's pieces and safe areas takes several seconds. The results are kept.
    """
    try:
        product_id = product_id_of(root, slug)
        for part in profiles.part_names(product_id):
            print_px, _ = catalog_print(root, slug, role_for(product_id, "R", part))
            safe_masks("R", print_px, product_id, part)
            for kind in ("outside", "lines"):
                board.template_overlay("R", kind, product_id, part)
    except (SystemExit, OSError, KeyError, ValueError):
        # The board still works; that tab reads its guide when it is first opened.
        pass


def find_running(first: int = 8765, count: int = 50) -> str | None:
    """The address of a designer board that is already running on this machine, or None."""
    import urllib.request

    for port in range(first, first + count):
        url = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(url + "/hub.json", timeout=0.4) as response:
                if json.loads(response.read().decode("utf-8")).get("stepweave_board"):
                    return url
        except (OSError, ValueError):
            continue
    return None


def _parse(argv: list[str] | None):
    parser = argparse.ArgumentParser(description="Serve the shoe designer board.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", default="it001")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address. Keep 127.0.0.1; do not use 0.0.0.0.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--separate", action="store_true", help="Start a board of its own even when one is already running.")
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit(
            "The designer board binds to localhost only. Do not use --host 0.0.0.0."
        )
    return args


def serve(argv: list[str] | None = None):
    """Bind the board and return the server. The caller starts or stops it."""
    args = _parse(argv)
    root = repo_root()
    folder = _scene_folder(root, args.slug, args.iteration)
    if not (folder / f"{args.slug}_{args.iteration}_transforms.json").is_file():
        raise SystemExit(
            f"Missing the scene in {folder}. Save a scene before opening the board."
        )
    handler = type(
        "BoundHubHandler",
        (HubHandler,),
        {"root": root, "slug": args.slug, "iteration": args.iteration, "token": secrets.token_urlsafe(24)},
    )
    httpd = None
    port = args.port
    for candidate in range(port, port + 10):
        try:
            httpd = BoardServer((args.host, candidate), handler)
            port = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("The designer board could not open a local port.")
    httpd.root, httpd.first_slug, httpd.default_iteration, httpd._designs = root, args.slug, args.iteration, {}
    httpd.design(args.slug)
    httpd.url = f"http://{args.host}:{port}"  # type: ignore[attr-defined]
    httpd.open_browser = not args.no_browser  # type: ignore[attr-defined]
    threading.Thread(target=warm, args=(root, args.slug), daemon=True).start()
    return httpd


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    running = None if args.separate else find_running()
    if running:
        # One board serves every design. Open this one on it instead of starting another.
        url = f"{running}/d/{args.slug}/"
        print(f"A designer board is already running. This design is at {url}")
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except OSError:
                pass
        return 0
    httpd = serve(argv)
    print(f"Designer board at {httpd.url}")
    if httpd.open_browser:
        try:
            webbrowser.open(httpd.url)
        except OSError:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("Designer board stopped.")
    return 0


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
