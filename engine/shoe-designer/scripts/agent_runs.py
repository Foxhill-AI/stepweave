"""Run the Cursor CLI agent from the designer board, one job at a time.

The agent only writes files inside the run folder. The board checks what it
wrote, then applies accepted moves with critique.py and placed drawings with
the draft, so iterations are never overwritten.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

import board
import critique
from template_record import design_dir, iteration_dir

MAX_ROUNDS = 5
AGENT_TIMEOUT_S = 40 * 60
AGENT_ENV = "STEPWEAVE_AGENT_CMD"
IMAGE_TOOL_ENV = "STEPWEAVE_IMAGE_TOOL"
PROMPT_WAIT_S = 30 * 60
DEFAULT_MODEL = re.compile(r"opus.*5[.\-]5|5[.\-]5.*opus", re.IGNORECASE)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
MODEL_LINE = re.compile(r"^([A-Za-z0-9][\w.\-]*)\s+[-–]\s+(.+?)\s*(\((?:current|default)[^)]*\))?$")

# Words that point at a trademark the content rule rejects. The agent applies
# the full rule; this list catches the plain cases before it starts.
# A name that is also an ordinary word or a first name (apple, amazon, mario,
# converse) is listed only in a form that points at the brand, so "apple
# orchard" or lettering for someone named Mario is not refused here.
BLOCKED_NAMES = (
    "nike", "adidas", "reebok", "new balance", "asics", "skechers", "under armour", "air jordan",
    "converse shoe", "converse shoes", "converse all star", "chuck taylor", "chuck taylors",
    "iphone", "google", "microsoft", "facebook", "instagram", "samsung", "nvidia",
    "apple logo", "apple inc", "windows logo", "amazon logo", "amazon prime", "tesla logo",
    "intel logo", "intel inside",
    "disney", "mickey mouse", "minnie mouse", "pixar", "donald duck",
    "marvel", "spider-man", "spiderman", "iron man", "avengers", "incredible hulk", "the hulk",
    "captain america",
    "nintendo", "super mario", "mario bros", "mario kart", "legend of zelda", "pokemon", "pokémon", "pikachu",
    "star wars", "darth vader", "yoda", "batman", "superman", "hello kitty", "sonic the hedgehog",
)


class RunError(Exception):
    """A run stopped with a message for the person at the board."""


def content_rule_hit(text: str) -> str | None:
    words = " " + re.sub(r"[^a-z0-9é\- ]", " ", (text or "").lower()) + " "
    for name in BLOCKED_NAMES:
        if f" {name} " in words:
            return name
    return None


def image_tool() -> str:
    """Who draws a redraw: "gemini" through gen_image.py, or "agent" with the Cursor agent's own tool.

    Gemini is used when GEMINI_API_KEY is set. STEPWEAVE_IMAGE_TOOL names one outright.
    """
    named = os.environ.get(IMAGE_TOOL_ENV, "").strip().lower()
    if named in {"gemini", "agent"}:
        return named
    from printful_http import load_env

    load_env()
    return "gemini" if os.environ.get("GEMINI_API_KEY", "").strip() else "agent"


def agent_command() -> list[str]:
    """The command that starts the Cursor CLI agent. Tests set STEPWEAVE_AGENT_CMD."""
    override = os.environ.get(AGENT_ENV)
    if override:
        command = json.loads(override)
        if not isinstance(command, list) or not command:
            raise RunError(f"{AGENT_ENV} must be a JSON list.")
        return [str(part) for part in command]
    script = Path(os.environ.get("LOCALAPPDATA", "")) / "cursor-agent" / "cursor-agent.ps1"
    if sys.platform == "win32" and script.is_file():
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    for name in ("cursor-agent", "agent"):
        found = shutil.which(name)
        if found:
            return [found]
    raise RunError("The Cursor CLI agent is not installed. Install it, then run `cursor-agent login`.")


def agent_failure(reported: str, log_text: str, code: int | None) -> str:
    """Why the agent stopped, in words for the person at the board.

    The CLI prints its events as JSON lines and its own errors as plain lines. Only the plain lines say why.
    """
    plain = []
    for raw in ANSI.sub("", log_text).splitlines():
        line = raw.strip()
        if not line or line.startswith("{"):
            continue
        # The CLI prefixes its errors with one letter and a colon.
        plain.append(re.sub(r"^[A-Za-z]:\s+", "", line))
    said = " ".join([reported, *plain]).lower()
    if "usage limit" in said or "spend limit" in said:
        reset = re.search(r"reset[^.]*?on (\d{1,2}/\d{1,2}/\d{4})", " ".join(plain))
        when = f" The limit resets on {reset.group(1)}." if reset else ""
        return (
            "Your Cursor account has reached its usage limit for this model. "
            "Pick another model in the AI designer list (Auto usually still works) and run again." + when
        )
    if "authentication" in said or "not logged in" in said or "login" in said:
        return "The Cursor CLI is not signed in. Run `cursor-agent login` in a terminal, then run again."
    if "writableiterable is closed" in said:
        return (
            "The Cursor agent closed before it answered. That usually means the account cannot use this model "
            "right now, often because its usage limit is reached. Pick another model in the AI designer list (Auto usually still works) and run again."
        )
    why = reported or (plain[-1] if plain else "")
    return f"The agent stopped with an error: {why[:300] or code}"


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def list_models(command: list[str]) -> dict:
    """Models this account can use, with Claude Opus 5.5 chosen when it is listed."""
    try:
        done = subprocess.run(
            [*command, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=_no_window(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ready": False, "models": [], "default": None, "why": f"The Cursor CLI did not answer: {exc}"}
    text = ANSI.sub("", (done.stdout or "") + "\n" + (done.stderr or ""))
    models = []
    for raw in text.splitlines():
        match = MODEL_LINE.match(raw.strip())
        if match:
            models.append({"id": match.group(1), "label": match.group(2).strip()})
    if not models:
        why = "The Cursor CLI lists no models for this account."
        if "authentication" in text.lower() or "login" in text.lower():
            why = "The Cursor CLI is not signed in."
        return {"ready": False, "models": [], "default": None, "why": why}
    default = next((m["id"] for m in models if DEFAULT_MODEL.search(m["id"] + " " + m["label"])), models[0]["id"])
    return {"ready": True, "models": models, "default": default, "why": ""}


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RunError(f"The agent did not write a readable {path.name}.") from exc


def _printing_layers(scene: dict) -> list[str]:
    return [layer["name"] for layer in scene["layers"] if not board._guide_layer(layer)]


def check_critique(payload: dict, scene: dict) -> dict:
    """The critique the agent wrote, in the shape critique.py accepts."""
    try:
        checks = critique._checks(payload)
        score = critique._score(payload)
        proposals = critique._proposals(payload)
    except SystemExit as exc:
        raise RunError(f"The agent's critique was refused: {exc}") from exc
    kinds = {layer["name"]: layer["kind"] for layer in scene["layers"] if not board._guide_layer(layer)}
    clean = []
    for item in proposals:
        layer = item["layer"]
        if layer not in kinds:
            raise RunError(f"The agent proposed a change to {layer}, which is not a printing layer.")
        try:
            dx = float(item.get("dx_mm") or 0)
            dy = float(item.get("dy_mm") or 0)
            scale_by = None if item.get("scale_by") in (None, "") else float(item["scale_by"])
            turn = None if item.get("turn_deg") in (None, "") else float(item["turn_deg"])
        except (TypeError, ValueError) as exc:
            raise RunError("A proposed move, scale, or turn was not a number.") from exc
        if abs(dx) > 120 or abs(dy) > 120:
            raise RunError(f"The agent proposed moving {layer} more than 120 mm.")
        if turn is not None and kinds[layer] == "text":
            raise RunError("Lettering follows the sole curve. The agent proposed turning it.")
        redraw = str(item.get("redraw") or "").strip()
        if redraw and kinds[layer] != "image":
            raise RunError(f"The agent proposed redrawing {layer}, which is not a picture.")
        hit = content_rule_hit(redraw)
        if hit:
            raise RunError(f'The agent proposed a redraw naming "{hit}", which the content rule rejects.')
        entry = {"id": str(item["id"]), "layer": layer, "dx_mm": dx, "dy_mm": dy, "note": str(item.get("note") or "")}
        if scale_by is not None and scale_by != 1:
            entry["scale_by"] = scale_by
        if turn:
            entry["turn_deg"] = turn
        if redraw:
            entry["redraw"] = redraw[:300]
        clean.append(entry)
    return {
        "score": score,
        "checks": [{"id": c["id"], "pass": c["pass"], "note": str(c.get("note") or "")} for c in checks],
        "proposals": clean,
        "summary": str(payload.get("summary") or ""),
    }


class Runner:
    """One agent job at a time for one design."""

    def __init__(self, root: Path, slug: str):
        self.root = root
        self.slug = slug
        self._lock = threading.Lock()
        self._job: dict | None = None
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._models: dict | None = None
        self._models_at = 0.0
        self._answered = threading.Event()
        self._answer: dict | None = None
        self._cancelled = False  # the person said no to a prompt: the run stops, it did not fail

    # ---------- models ----------
    def models(self, refresh: bool = False) -> dict:
        if refresh or self._models is None or not self._models["ready"] or time.time() - self._models_at > 600:
            try:
                self._models = list_models(agent_command())
            except RunError as exc:
                self._models = {"ready": False, "models": [], "default": None, "why": str(exc)}
            self._models_at = time.time()
        return self._models

    def _label(self, model: str) -> str:
        info = self.models()
        for item in info["models"]:
            if item["id"] == model:
                return "Cursor · " + item["label"]
        raise RunError(f"{model} is not on this account's model list.")

    # ---------- state ----------
    def busy(self) -> bool:
        with self._lock:
            # A prompt waiting for a yes holds the design too: the picture is placed when it comes back.
            return bool(self._job and self._job["status"] in {"running", "prompt"})

    def status(self) -> dict:
        with self._lock:
            if not self._job:
                return {"status": "idle"}
            job = json.loads(json.dumps(self._job))
        progress = Path(job.pop("progress_path"))
        if job["status"] == "running" and progress.is_file():
            lines = [line.strip() for line in progress.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
            if lines:
                job["step"] = lines[-1][:160]
        job["elapsed_s"] = round((job.get("finished") or time.time()) - job["started"], 1)
        return job

    def _set(self, **changes) -> None:
        with self._lock:
            if not self._job:
                return
            self._job.update(changes)
            record = dict(self._job)
        folder = Path(record["folder"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "run.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    def _finish(self, status: str, message: str, **changes) -> None:
        self._set(status=status, message=message, finished=time.time(), **changes)

    def _new_job(self, mode: str, model: str, **extra) -> dict:
        label = self._label(model)
        with self._lock:
            if self._job and self._job["status"] in {"running", "prompt", "review", "confirm"}:
                raise RunError("An AI run is already open on this design. Finish or stop it first.")
            stamp = time.strftime("%Y%m%d-%H%M%S")
            folder = design_dir(self.root, self.slug) / "board" / "runs" / f"{stamp}-{mode}"
            folder.mkdir(parents=True, exist_ok=True)
            self._stop.clear()
            self._cancelled = False
            self._job = {
                "id": folder.name,
                "mode": mode,
                "model": model,
                "label": label,
                "status": "running",
                "step": "Starting the agent…",
                "activity": "",
                "message": "",
                "started": time.time(),
                "finished": None,
                "round": 0,
                "max_rounds": MAX_ROUNDS if mode == "complete" else 1,
                "made": [],
                "critique": None,
                "folder": str(folder),
                "progress_path": str(folder / "progress.txt"),
                **extra,
            }
            return dict(self._job)

    # ---------- agent process ----------
    def _agent(self, folder: Path, name: str, prompt: str, model: str) -> None:
        prompt_path = folder / f"{name}-prompt.md"
        prompt_path.write_text(prompt, encoding="utf-8")
        ask = f"Read {_relative(self.root, prompt_path)} and do exactly what it says. Then stop."
        command = [*agent_command(), "-p", "--output-format", "stream-json", "--force", "--model", model,
                   "--workspace", str(self.root), ask]
        log = (folder / f"{name}-agent.log").open("w", encoding="utf-8")
        try:
            self._proc = subprocess.Popen(
                command,
                cwd=self.root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_no_window(),
            )
        except OSError as exc:
            log.close()
            raise RunError(f"The Cursor CLI agent did not start: {exc}") from exc
        timer = threading.Timer(AGENT_TIMEOUT_S, self._kill)
        timer.start()
        failed = ""
        try:
            for line in self._proc.stdout:
                log.write(line)
                log.flush()
                failed = self._read_event(line) or failed
            code = self._proc.wait()
        finally:
            timer.cancel()
            log.close()
            self._proc = None
        if self._stop.is_set():
            raise RunError("Stopped.")
        if code != 0 or failed:
            log_text = (folder / f"{name}-agent.log").read_text(encoding="utf-8", errors="replace")
            raise RunError(agent_failure(failed, log_text, code))

    def _read_event(self, line: str) -> str:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return ""
        kind = event.get("type")
        if kind == "assistant":
            parts = (event.get("message") or {}).get("content") or []
            text = " ".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()
            if text:
                self._set(activity=text.splitlines()[-1][:180])
        elif kind == "tool_call" and event.get("subtype") == "started":
            call = event.get("tool_call") or {}
            tool = next(iter(call), "a tool")
            self._set(activity="Using " + re.sub(r"ToolCall$", "", tool).replace("_", " ") + "…")
        elif kind == "result" and event.get("is_error"):
            return str(event.get("result") or "The agent reported an error.")
        return ""

    def _kill(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=_no_window())
        else:
            proc.kill()

    def stop(self) -> dict:
        with self._lock:
            job = self._job
            if not job or job["status"] not in {"running", "prompt", "review", "confirm"}:
                raise RunError("No AI run is open.")
            running = job["status"] in {"running", "prompt"}
        self._stop.set()
        self._answered.set()
        self._kill()
        if not running:
            self._finish("stopped", "Closed without applying anything.")
        return self.status()

    # ---------- iteration runs ----------
    def start_rounds(self, mode: str, model: str, iteration: str) -> dict:
        if mode not in {"iteration", "complete"}:
            raise RunError("Run one iteration or run to completion.")
        job = self._new_job(mode, model, iteration=iteration)
        threading.Thread(target=self._rounds, args=(job,), daemon=True).start()
        return self.status()

    def _current(self) -> str:
        return (design_dir(self.root, self.slug) / "current-iteration.txt").read_text(encoding="utf-8").strip()

    def _rounds(self, job: dict) -> None:
        try:
            for number in range(1, job["max_rounds"] + 1):
                iteration = self._current()
                self._set(round=number, iteration=iteration, critique=None, step="Starting the agent…", activity="")
                found = self._critique(Path(job["folder"]), iteration, job["model"], number)
                self._set(critique=found)
                if critique.stop_rule_met(found):
                    self._set(status="confirm", step="Stop rule met",
                              message=f"Every check passes and {iteration} scores {found['score']:g}. Confirm the stop.")
                    return
                if job["mode"] == "iteration":
                    if not found["proposals"]:
                        self._finish("done", f"{iteration} scores {found['score']:g}. The AI proposed no changes; edit on the board and run again.")
                        return
                    self._set(status="review", step="Your decision",
                              message=f"{iteration} scores {found['score']:g}. Accept or reject each change, then apply.")
                    return
                if not found["proposals"]:
                    self._finish("done", f"Stopped at {iteration}: score {found['score']:g}, and the AI proposed no changes. Edit on the board, then run again.")
                    return
                decisions = {item["id"]: True for item in found["proposals"]}
                found = self._draw_redraws(job, iteration, found, decisions)
                made = self._apply(iteration, found, decisions)
                self._set(made=self.status()["made"] + [made])
            self._finish("done", f"Reached the cap of {MAX_ROUNDS} iterations without meeting the stop rule. Review {self._current()} on the board.")
        except RunError as exc:
            self._finish("stopped" if self._stop.is_set() or self._cancelled else "failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._finish("failed", f"The run failed: {exc}")

    def _critique(self, folder: Path, iteration: str, model: str, number: int) -> dict:
        out = folder / f"critique-{iteration}.json"
        if out.exists():
            out.unlink()
        self._agent(folder, f"round{number}-{iteration}", self._critique_prompt(folder, iteration, out), model)
        scene = critique.load_scene(iteration_dir(self.root, self.slug, iteration), self.slug, iteration)
        return check_critique(_read_json(out), scene)

    def _apply(self, iteration: str, found: dict, decisions: dict) -> str:
        nxt = board.next_iteration(self.root, self.slug)
        folder = iteration_dir(self.root, self.slug, iteration)
        payload = {key: found[key] for key in ("score", "checks", "proposals")}
        try:
            critique.review(self.root, self.slug, iteration, nxt, payload, decisions)
        except SystemExit as exc:
            raise RunError(str(exc)) from exc
        (folder / "decisions.json").write_text(json.dumps(decisions, indent=2), encoding="utf-8")
        (design_dir(self.root, self.slug) / "current-iteration.txt").write_text(nxt + "\n", encoding="utf-8")
        return nxt

    def decide(self, decisions: dict) -> dict:
        with self._lock:
            job = self._job
            if not job or job["status"] != "review":
                raise RunError("There are no proposals waiting for a decision.")
            found = job["critique"]
            iteration = job["iteration"]
        ids = [item["id"] for item in found["proposals"]]
        if not isinstance(decisions, dict) or sorted(decisions) != sorted(ids):
            raise RunError("Accept or reject every proposed change.")
        draft = board.load_draft(self.root, self.slug, iteration)
        if board.changed_layers(draft):
            raise RunError("The board has unsaved edits. Save them as an iteration or reset them, then apply.")
        decisions = {key: bool(value) for key, value in decisions.items()}
        if any(item.get("redraw") and decisions[item["id"]] for item in found["proposals"]):
            self._stop.clear()
            self._set(status="running", step="Redrawing the accepted pictures…", activity="")
            threading.Thread(target=self._decide_with_redraws, args=(dict(self._job), iteration, found, decisions), daemon=True).start()
            return self.status()
        self._finish_decide(iteration, found, decisions)
        return self.status()

    def _finish_decide(self, iteration: str, found: dict, decisions: dict) -> None:
        made = self._apply(iteration, found, decisions)
        accepted = sum(1 for value in decisions.values() if value)
        self._finish("done", f"Wrote {made} with {accepted} of {len(decisions)} changes. {iteration} is unchanged.", made=[made])

    def _decide_with_redraws(self, job: dict, iteration: str, found: dict, decisions: dict) -> None:
        try:
            found = self._draw_redraws(job, iteration, found, decisions)
            self._finish_decide(iteration, found, decisions)
        except RunError as exc:
            self._finish("stopped" if self._stop.is_set() or self._cancelled else "failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._finish("failed", f"The run failed: {exc}")

    def _draw_redraws(self, job: dict, iteration: str, found: dict, decisions: dict) -> dict:
        """Draw a new picture for each accepted redraw proposal and name it in the proposal."""
        found = json.loads(json.dumps(found))
        scene = critique.load_scene(iteration_dir(self.root, self.slug, iteration), self.slug, iteration)
        for proposal in found["proposals"]:
            if not proposal.get("redraw") or not decisions.get(proposal["id"]):
                continue
            layer = next(item for item in scene["layers"] if item["name"] == proposal["layer"])
            current = scene_file(self.root, layer)
            target = self._next_asset(current)
            self._set(step=f"Redrawing {layer['name']}…")
            self._draw(Path(job["folder"]), f"redraw-{proposal['id']}", layer, current, target, proposal["redraw"], job["model"])
            proposal["file"] = _relative(self.root, target)
            self._set(critique=found)
        return found

    def confirm(self, stop: bool) -> dict:
        with self._lock:
            job = self._job
            if not job or job["status"] != "confirm":
                raise RunError("Nothing is waiting for a stop confirmation.")
            found = job["critique"]
            iteration = job["iteration"]
        if not stop:
            self._finish("done", f"Kept designing. {iteration} stays the current iteration.")
            return self.status()
        payload = {key: found[key] for key in ("score", "checks", "proposals")}
        try:
            critique.review(self.root, self.slug, iteration, board.next_iteration(self.root, self.slug), payload, {})
        except SystemExit as exc:
            if not str(exc).startswith("Stop rule met"):
                raise RunError(str(exc)) from exc
        record = {"iteration": iteration, "score": found["score"], "confirmed": time.strftime("%Y-%m-%d %H:%M"), "by": "customer, on the designer board"}
        path = design_dir(self.root, self.slug) / "board" / "stop.json"
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        self._finish("done", f"Stop confirmed at {iteration}. The right shoe is finished.", confirmed=iteration)
        return self.status()

    def accept_anyway(self, iteration: str, reason: str) -> dict:
        """The customer finishes the right shoe with checks still failing. Nothing is marked as passed."""
        import accept_stop

        with self._lock:
            job = self._job
            if job and job["status"] in {"running", "prompt"}:
                raise RunError("The AI is working on this design. Wait for it, or stop the run.")
            found = job.get("critique") if job and job.get("iteration") == iteration else None
            open_review = bool(job and job["status"] == "review" and found)
        draft = board.load_draft(self.root, self.slug, iteration)
        if board.changed_layers(draft):
            raise RunError("The board has unsaved edits. Save them as an iteration and get a new Printful photo first.")
        folder = iteration_dir(self.root, self.slug, iteration)
        if found and not (folder / "critique.json").is_file():
            # The critique from this run is written as it stands. Its proposals were not applied.
            payload = {key: found[key] for key in ("score", "checks", "proposals")}
            notes = [{**item, "accepted": False} for item in found["proposals"]]
            critique._write_review(folder, payload, notes)
        try:
            record = accept_stop.accept(self.root, self.slug, iteration, reason)
        except SystemExit as exc:
            raise RunError(str(exc)) from exc
        if open_review:
            self._finish("done", f"Finished at {iteration} with your approval. The left shoe is unlocked.", confirmed=iteration)
        return record

    def _critique_prompt(self, folder: Path, iteration: str, out: Path) -> str:
        root = self.root
        design = design_dir(root, self.slug)
        current = iteration_dir(root, self.slug, iteration)
        scene = critique.load_scene(current, self.slug, iteration)
        photos = board.latest_photos(root, self.slug)
        if photos:
            shots = iteration_dir(root, self.slug, photos["iteration"]) / "mockups"
            photo_text = f"{photos['iteration']}: " + ", ".join(
                f"`{_relative(root, shots / item['file'])}` ({item['label']})" for item in photos["photos"]
            )
        else:
            photo_text = "none saved yet"
        edits = sorted(design.glob("03-iterations/*/board.json"))
        edit_text = "\n".join(f"- `{_relative(root, path)}`" for path in edits[-4:]) or "- none"
        layers = ", ".join(f"`{name}`" for name in _printing_layers(scene))
        checks = ", ".join(f"`{name}`" for name in critique.CHECKS)
        return f"""# StepWeave designer board run

KIND: critique
SLUG: {self.slug}
ITERATION: {iteration}
CRITIQUE_FILE: {_relative(root, out)}
PROGRESS_FILE: {_relative(root, folder / "progress.txt")}

The person at the designer board started this run and makes the decisions. Use the shoe-designer skill: read `.cursor/skills/shoe-designer/SKILL.md` and `docs/shoe-panel-design-workflow.md`. Do the critique of stage 6 (Refine) against the seven checks in SKILL.md for iteration {iteration} of the design `{self.slug}`, right shoe only.

Report progress by appending one short line at a time to PROGRESS_FILE. Start each line with the check you are on, for example `Seven checks: outside seam`.

Look at:
- The print square `{_relative(root, current / "print" / f"{self.slug}_{iteration}_R.png")}` and the panel extracts in `{_relative(root, current / "regions")}`.
- The scene `{_relative(root, current / f"{self.slug}_{iteration}_transforms.json")}`.
- The chosen concept and the reference views in `{_relative(root, design / "01-concept")}`.
- The customer's own inspiration pictures, when `{_relative(root, design / "01-concept" / "inspiration")}` exists, and their notes in `intake.json` beside it. They show what the customer wants; the chosen concept is still what the score measures.
- The newest saved Printful photos, {photo_text}. They may come from an iteration older than {iteration}; say so when it matters.
- The user's board edits. They are decisions; do not propose undoing them:
{edit_text}
- Earlier `critique.json` and `changes.md` files in `{_relative(root, design / "03-iterations")}`.

Write CRITIQUE_FILE as JSON with this shape:

```json
{{"score": 6, "summary": "Two plain sentences for the user.",
  "checks": [{{"id": "outside-seam", "pass": true, "note": "..."}}],
  "proposals": [{{"id": "p1", "layer": "volcano", "dx_mm": 4, "dy_mm": -2, "note": "Why this move."}},
                {{"id": "p2", "layer": "moon", "scale_by": 1.3, "turn_deg": -10, "note": "Why."}},
                {{"id": "p3", "layer": "hills", "redraw": "What the new picture should look like.", "note": "Why."}}]}}
```

- Include all 7 checks: {checks}.
- `concept-style` passes when the printed panels have the chosen concept's style and feel (its brushwork, texture, light, flow, and level of detail) and the main subjects read at shoe size. Plain flat shapes in place of a painterly concept fail it. Anything that crosses a seam stays bold and simple.
- Propose changes only for these printing layers: {layers}. Never a `guide-` layer. A proposal can combine:
  - a move: `dx_mm` and `dy_mm`, in millimetres in the print square; +dx_mm is right, +dy_mm is down; under 120 mm each;
  - a resize: `scale_by`, a factor from 0.5 to 2 applied to the current scale;
  - a turn: `turn_deg`, degrees counterclockwise, from -180 to 180 (not for lettering);
  - a redraw, for picture layers only: `redraw`, one or two sentences directing a new picture in the concept's style. Use it when a picture looks flat, plain, or unlike the concept. The board draws it only if the person accepts it.
- The score is how close the printed areas are to the concept, from 1 to 10, including how much of its style and flow they keep. Do not write a passing critique before the stop rule is met: every check passes and the score is 8 or higher.
- Apply the content rule in SKILL.md. If the design breaks it, fail `concept-style`, give no proposals, and say why in the summary.
- Do not run `critique.py`, `scene_board.py`, or `mockup.py`. Do not upload, host, or send anything to Printful. Do not create or change iteration folders. Write only CRITIQUE_FILE and PROGRESS_FILE.
- Never print or repeat the Printful token.
"""

    # ---------- ask ----------
    def start_ask(self, model: str, iteration: str, shoe: str, part: str, request: str) -> dict:
        """The person types what they want changed. The agent answers with edits; the board applies them to the draft."""
        request = " ".join(str(request or "").split())[:600]
        if not request:
            raise RunError("Type what you would like changed first.")
        hit = content_rule_hit(request)
        if hit:
            raise RunError(f'"{hit}" is a trademark the content rule rejects. Ask for the change another way.')
        job = self._new_job("ask", model, iteration=iteration, shoe=shoe, part=part, asked=request, applied=[], skipped=[])
        threading.Thread(target=self._ask, args=(job,), daemon=True).start()
        return self.status()

    def _ask(self, job: dict) -> None:
        try:
            self._set(round=1)
            folder = Path(job["folder"])
            draft = board.load_draft(self.root, self.slug, job["iteration"], job["shoe"], job["part"])
            result = folder / "ask-result.json"
            facts = ask_facts(self.root, self.slug, draft["scene"])
            (folder / "ask-scene.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
            preview = folder / "ask-preview.png"
            from scene import render_print

            render_print(draft["scene"]).resize((1000, 1000), Image.Resampling.LANCZOS).save(preview, "PNG")
            self._agent(folder, "ask", self._ask_prompt(folder, job, facts, preview, result), job["model"])
            answer = _read_json(result)
            if answer.get("refused"):
                raise RunError(f"The AI declined under the content rule: {answer['refused']}")
            # Read the draft again: it is the one on disk that the board shows.
            draft = board.load_draft(self.root, self.slug, job["iteration"], job["shoe"], job["part"])
            applied, skipped = apply_ask(self.root, self.slug, draft, answer)
            if applied:
                board.save_draft(self.root, self.slug, draft)
            note = " ".join(str(answer.get("note") or "").split())[:400]
            cannot = " ".join(str(answer.get("cannot") or "").split())[:300]
            parts = [note or ("Changed " + ", ".join(applied) + "." if applied else "The AI made no changes.")]
            if cannot:
                parts.append("Not done: " + cannot)
            if skipped:
                parts.append("The board refused: " + " ".join(skipped))
            if applied:
                parts.append("The changes are in your draft. Undo takes them back; Save iteration keeps them.")
            self._finish("done", " ".join(parts), applied=applied, skipped=skipped)
        except RunError as exc:
            self._finish("stopped" if self._stop.is_set() or self._cancelled else "failed", str(exc))
        except SystemExit as exc:
            self._finish("failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._finish("failed", f"The request failed: {exc}")

    def _ask_prompt(self, folder: Path, job: dict, facts: dict, preview: Path, result: Path) -> str:
        root = self.root
        design = design_dir(root, self.slug)
        layers = ", ".join(f"`{layer['name']}` ({layer['kind']})" for layer in facts["layers"]) or "none"
        return f"""# StepWeave designer board run

KIND: ask
SLUG: {self.slug}
SCENE_FILE: {_relative(root, folder / "ask-scene.json")}
PREVIEW_FILE: {_relative(root, preview)}
RESULT_FILE: {_relative(root, result)}
PROGRESS_FILE: {_relative(root, folder / "progress.txt")}

The person at the designer board is designing a {facts['shoe_title']}. They have the {facts['shoe']} shoe open, on the print file "{facts['print_file']}". They typed this request:

> {job['asked']}

Turn the request into edits to the layers of that print file. You do not edit the design yourself: you write RESULT_FILE, and the board checks each edit and applies it to the person's unsaved draft, where they can undo it.

Report progress by appending one short line at a time to PROGRESS_FILE.

Read first:
- SCENE_FILE. It holds every layer as it is now, the colors and lettering styles the board allows, the logo spots on this print file, and where each piece of the shoe lies in the print square.
- PREVIEW_FILE, a picture of this print file as it would print, 1000 px for the whole square. Use it to see which way the pieces face.
- `{_relative(root, design / "01-concept" / "brief.md")}` when it exists, for what the customer wants.

Write RESULT_FILE as JSON with this shape:

```json
{{"changes": [{{"layer": "lettering", "set": {{"fill": "#FFFFFF", "size_mm": 18}}}},
              {{"layer": "logo-front", "set": {{"scale": 1.2, "y": 108.5}}}},
              {{"add_logo": "front"}},
              {{"remove_logo": "logo-tongue"}}],
  "note": "One or two plain sentences telling the person what you changed.",
  "cannot": "Anything they asked for that these edits cannot do. Leave it out when you did everything."}}
```

Rules for `set`. Give new values, not differences: read the current value in SCENE_FILE and work out the new one.
- The layers you may change: {layers}. Never a `guide-` layer.
- `x`, `y`: where the layer sits, in millimetres in the print square. The square is {facts['square_mm']} mm on a side; +x is right and +y is down. To move a layer, add to its current `x` or `y`.
- `scale`: the layer's size as a multiple of its drawn size. To make something 20% bigger, multiply the current `scale` by 1.2.
- `rotation`: degrees counterclockwise. Not for lettering, which follows the sole.
- `visible`: true or false.
- Lettering layers (kind `text`) also take `text` (60 characters at most), `fill` and `stroke` (a hex color from `colors` in SCENE_FILE; `stroke` may be "" for no outline), `size_mm` (letter height, 3 to 60), `offset_mm` (height above the sole edge, 0 to 120), `font` (an `id` from `fonts`), and `x` with `width` (the stretch along the sole, in millimetres, that the words sit in). `lettering` in SCENE_FILE says how much room the wording needs and has; do not make wording longer than its room.
- A logo that is a picture (it has a `file`) takes only `x`, `y`, `scale`, `rotation`, and `visible`. It must stay inside its safe area; the board stops a move at the edge.
- Effects: `opacity` (0.05 to 1) on anything but a logo; `glow` as {{"color": "#hex from colors", "radius_mm": 0.5 to 30, "strength": 0.05 to 1}} or null to turn it off, not on logos; `gradient` as {{"to": "#hex from colors", "angle": degrees}} or null, on rectangles and shapes only; `feather_mm` (0 to 20), not on lettering or logos.
- `add_logo` takes a spot name from `logo_spots` whose `taken` is false. `remove_logo` takes a logo layer's name.
- Colors come only from `colors`. If the person asks for a color that is not there, use the closest one and say so in `note`.
- You cannot draw new pictures, add new lettering layers, or change another print file or the other shoe. Say so in `cannot` when asked.
- If the request is a question, or is unclear, make no changes and answer in `note`.
- Apply the content rule in `.cursor/skills/shoe-designer/SKILL.md` to the request and to any wording. If it matches, write RESULT_FILE as `{{"refused": "why, in one sentence"}}`.

Write only RESULT_FILE and PROGRESS_FILE. Do not run any script. Do not change scene, transforms, draft, or iteration files. Do not upload anything. Never print or repeat the Printful token.
"""

    # ---------- redraw ----------
    def start_redraw(self, model: str, iteration: str, layer: dict, idea: str) -> dict:
        if layer.get("kind") != "image":
            raise RunError("Only picture layers can be redrawn. Edit lettering and logos on the board.")
        hit = content_rule_hit(idea) or content_rule_hit(layer["name"])
        if hit:
            raise RunError(f'"{hit}" is a trademark the content rule rejects. Describe the change another way.')
        current = scene_file(self.root, layer)
        target = self._next_asset(current)
        job = self._new_job("redraw", model, iteration=iteration, layer=layer["name"], idea=idea, file=_relative(self.root, target))
        threading.Thread(target=self._redraw, args=(job, layer, current, target, idea), daemon=True).start()
        return self.status()

    def _next_asset(self, current: Path) -> Path:
        assets = design_dir(self.root, self.slug) / "assets"
        stem = re.sub(r"-v\d+$", "", current.stem)
        number = 2
        while (assets / f"{stem}-v{number}.png").exists():
            number += 1
        return assets / f"{stem}-v{number}.png"

    def _draw(self, folder: Path, name: str, layer: dict, current: Path, target: Path, idea: str, model: str) -> str:
        """Draw one new picture at target. Returns a note about it."""
        if image_tool() == "gemini":
            return self._draw_gemini(folder, name, layer, current, target, idea, model)
        return self._draw_agent(folder, name, layer, current, target, idea, model)

    def answer_prompt(self, send: bool, prompt: str = "") -> dict:
        """The person's yes or no to sending the shown prompt to Google."""
        with self._lock:
            job = self._job
            if not job or job["status"] != "prompt":
                raise RunError("No prompt is waiting for an answer.")
            shown = str((job.get("pending") or {}).get("prompt") or "")
        text = " ".join(str(prompt or shown).split())
        if send:
            if not text:
                raise RunError("The prompt is empty.")
            hit = content_rule_hit(text)
            if hit:
                raise RunError(f'"{hit}" is a trademark the content rule rejects. Change the prompt.')
        self._answer = {"send": bool(send), "prompt": text}
        self._set(status="running", step="Sending the prompt to Gemini…" if send else "Cancelling…", activity="")
        self._answered.set()
        return self.status()

    def _ask_to_send(self, layer: dict, prompt: str, refs: list[Path]) -> str:
        """Show the prompt and the reference pictures, and wait for a yes. Returns the prompt to send."""
        self._answer = None
        self._cancelled = False
        self._answered.clear()
        self._set(
            status="prompt",
            step="Your decision",
            message=f"Read the prompt for {layer['name']}. Nothing goes to Google until you press Send.",
            pending={"layer": layer["name"], "prompt": prompt, "refs": [_relative(self.root, ref) for ref in refs]},
        )
        answered = self._answered.wait(PROMPT_WAIT_S)
        if self._stop.is_set():
            raise RunError("Stopped.")
        if not answered or not self._answer:
            self._set(status="running", pending=None)
            raise RunError("Nobody answered the prompt, so nothing was sent to Google.")
        self._set(pending=None)
        if not self._answer["send"]:
            self._cancelled = True
            raise RunError("Cancelled. Nothing was sent to Google, and the picture is unchanged.")
        return self._answer["prompt"]

    def _draw_gemini(self, folder: Path, name: str, layer: dict, current: Path, target: Path, idea: str, model: str) -> str:
        """The agent writes the prompt, the person approves it, Gemini draws, and the board fits the picture."""
        import cut_concept
        import gen_image

        result = folder / f"{name}-result.json"
        root = self.root
        with Image.open(current) as picture:
            size = picture.size
        backdrop = bool(layer.get("backdrop"))
        concept = board.concept_image(root, self.slug)
        refs = [current] + ([concept] if concept is not None else [])
        if backdrop:
            shape = (
                "It is a painted panel background. Ask for a painting that fills the whole frame edge to edge, with no "
                "subjects, no words, and no border, and with colors at its left and right ends close to the current picture's."
            )
        else:
            shape = (
                "It is a cut-out. Ask for the subject alone on a plain, flat background in one color the subject does not "
                "contain and that is far from every color in it. Name that color in the prompt. Ask for no shadow on the background and no words."
            )
        second = " and the chosen concept as its second" if concept is not None else ""
        prompt = f"""# StepWeave designer board run

KIND: redraw-prompt
SLUG: {self.slug}
LAYER: {layer['name']}
CURRENT_FILE: {_relative(root, current)}
PIXELS: {size[0]}x{size[1]}
RESULT_FILE: {_relative(root, result)}
PROGRESS_FILE: {_relative(root, folder / "progress.txt")}

The person at the designer board asked for a new variation of the `{layer['name']}` picture in the design `{self.slug}`. Their direction: {idea or "a fresh take on the same subject"}.

You do not draw it. You write the prompt for an image model. The board shows your prompt to the person, and sends it only after they approve it.

Report progress by appending one short line at a time to PROGRESS_FILE.

1. Apply the content rule in `.cursor/skills/shoe-designer/SKILL.md` to the direction and to the picture first. If it matches, write RESULT_FILE as `{{"refused": "why, in one sentence"}}` and stop.
2. Look at CURRENT_FILE, the chosen concept in `designs/{self.slug}/01-concept/`, and `designs/{self.slug}/01-concept/palette.md`.
3. Write the prompt in plain sentences. The image model receives CURRENT_FILE as its first reference picture{second}. Say what stays the same as the first reference and what changes. Keep the same subject and the same job in the scene, in the concept's own style: its brushwork, texture, light, and colors. {shape} Give the same proportions as CURRENT_FILE, {size[0]} by {size[1]}. Do not put a brand, a trademark, or a person's name in the prompt.
4. Write RESULT_FILE as `{{"prompt": "the prompt", "note": "one sentence about what will change"}}`.

Do not make a picture. Do not change any other file. Do not upload anything.
"""
        self._agent(folder, name, prompt, model)
        answer = _read_json(result)
        if answer.get("refused"):
            raise RunError(f"The AI declined under the content rule: {answer['refused']}")
        text = " ".join(str(answer.get("prompt") or "").split())
        if not text:
            raise RunError("The agent wrote no prompt.")
        hit = content_rule_hit(text)
        if hit:
            raise RunError(f'The prompt named "{hit}", which the content rule rejects. Nothing was sent.')
        text = self._ask_to_send(layer, text, refs)
        (folder / f"{name}-sent-prompt.txt").write_text(text, encoding="utf-8")
        self._set(step=f"Gemini is drawing {layer['name']}…")
        try:
            raw = gen_image.generate(root, self.slug, target.stem, text, refs, gen_image.DEFAULT_MODEL)
        except SystemExit as exc:
            raise RunError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise RunError(f"Gemini could not be reached: {type(exc).__name__}.") from exc
        with Image.open(raw) as made:
            art = made.convert("RGBA")
        if backdrop:
            art = ImageOps.fit(art, size, Image.Resampling.LANCZOS)
        else:
            art = cut_concept.cut(art, cut_concept.key_color(art), 40, 1.0)
            box = art.getchannel("A").getbbox()
            if box is None:
                raise RunError(f"Nothing was left of {raw.name} after its background was cleared.")
            art = art.crop(box)
        if target.exists():
            raise RunError(f"{target.name} already exists.")
        art.save(target, "PNG")
        if backdrop:
            check_painting(target)
        else:
            check_cutout(target)
        return f"{answer.get('note') or ''} Drawn by Gemini from {_relative(root, raw)}.".strip()

    def _draw_agent(self, folder: Path, name: str, layer: dict, current: Path, target: Path, idea: str, model: str) -> str:
        """Have the agent draw one new picture at target. Returns its note."""
        result = folder / f"{name}-result.json"
        root = self.root
        with Image.open(current) as picture:
            size = picture.size
        backdrop = bool(layer.get("backdrop"))
        if backdrop:
            shape = (
                "It is a painted panel background: it fills its whole rectangle, edge to edge, with no transparent background. "
                "Keep the colors at its left and right ends close to the current picture's, so the seams still match."
            )
        else:
            shape = "It is a cut-out: the background that touches the edges is fully transparent, and white inside the drawing stays."
        prompt = f"""# StepWeave designer board run

KIND: redraw
SLUG: {self.slug}
LAYER: {layer['name']}
CURRENT_FILE: {_relative(root, current)}
NEW_FILE: {_relative(root, target)}
PIXELS: {size[0]}x{size[1]}
RESULT_FILE: {_relative(root, result)}
PROGRESS_FILE: {_relative(root, folder / "progress.txt")}

The person at the designer board asked for a new variation of the `{layer['name']}` picture in the design `{self.slug}`. Their direction: {idea or "a fresh take on the same subject"}.

Report progress by appending one short line at a time to PROGRESS_FILE, for example `3. Shared scene: drawing the new {layer['name']}`.

1. Apply the content rule in `.cursor/skills/shoe-designer/SKILL.md` to the direction and to the picture first. If it matches, draw nothing and write RESULT_FILE as `{{"refused": "why, in one sentence"}}`.
2. Look at CURRENT_FILE, the chosen concept in `designs/{self.slug}/01-concept/`, and `designs/{self.slug}/01-concept/palette.md`. Keep the same subject and the same job in the scene. Paint it in the chosen concept's own style: its brushwork, texture, light, glow, and level of detail, in the concept's colors. Make it flat only if the concept is flat. The main subject must still read at shoe size.
3. Make the picture with an image generation tool, giving it the chosen concept as a reference image. Draw it in code only if you have no image tool, and then say so in the note. Save it as a PNG at NEW_FILE, {size[0]} x {size[1]} pixels, RGBA. {shape}
4. Write RESULT_FILE as `{{"file": "{_relative(root, target)}", "note": "one sentence about what changed"}}`.

Do not change CURRENT_FILE or any other file. Do not change scene, transforms, or iteration files. Do not upload anything.
"""
        self._agent(folder, name, prompt, model)
        answer = _read_json(result)
        if answer.get("refused"):
            raise RunError(f"The AI declined under the content rule: {answer['refused']}")
        if not target.is_file():
            raise RunError(f"The agent did not save {target.name}.")
        if backdrop:
            check_painting(target)
        else:
            check_cutout(target)
        return str(answer.get("note") or "")

    def _redraw(self, job: dict, layer: dict, current: Path, target: Path, idea: str) -> None:
        try:
            self._set(round=1)
            note = self._draw(Path(job["folder"]), "redraw", layer, current, target, idea, job["model"])
            with Image.open(target) as picture:
                width, height = picture.size
            draft = board.load_draft(self.root, self.slug, job["iteration"])
            placed = next(item for item in draft["scene"]["layers"] if item["name"] == layer["name"])
            placed["file"] = _relative(self.root, target)
            placed["height"] = round(float(placed["width"]) * height / width, 3)
            board.save_draft(self.root, self.slug, draft)
            self._finish("done", f"Placed {target.name} in the draft. {note} Reset the layer to put the original back.".strip(), redrawn=layer["name"])
        except RunError as exc:
            self._finish("stopped" if self._stop.is_set() or self._cancelled else "failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            self._finish("failed", f"The redraw failed: {exc}")


def _logo_path(root: Path, slug: str) -> str | None:
    import intake

    path = intake.logo_file(root, slug)
    return None if path is None else _relative(root, path)


def ask_facts(root: Path, slug: str, scene: dict) -> dict:
    """What the agent needs to know to turn a typed request into edits to this print file."""
    import profiles
    from scene import _ppm, _product_id, lettering_fit, scene_masks

    product_id = _product_id(scene)
    shoe_profile = profiles.profile(product_id)
    part = scene.get("part") or profiles.main_part(product_id)
    spec = profiles.part(product_id, part)
    ppm = _ppm(scene)
    pieces = {}
    for name, mask in scene_masks(scene).items():
        box = mask.getbbox()
        if box:
            pieces[name] = {key: round(value / ppm, 1) for key, value in zip(("left", "top", "right", "bottom"), box)}
    layers = [layer for layer in scene["layers"] if not board._guide_layer(layer)]
    taken = {layer.get("placement") for layer in layers if layer["kind"] == "logo"}
    lettering = {}
    if spec["lettering_piece"]:
        lettering = {layer["name"]: lettering_fit(scene, layer["name"]) for layer in layers if layer["kind"] == "text" and layer.get("text")}
    return {
        "shoe_title": shoe_profile["title"],
        "shoe": "left" if scene.get("shoe") == "L" else "right",
        "print_file": spec["title"],
        "square_mm": round(float(scene["width_mm"]), 1),
        "pieces_mm": pieces,
        "layers": layers,
        "colors": board.text_palette(root, slug)["colors"],
        "fonts": [{"id": item["id"], "label": item.get("label", item["id"])} for item in board.text_fonts(root, slug)],
        "logo_spots": {
            spot: {"label": item["label"], "hint": item["hint"], "layer": item["name"], "taken": spot in taken}
            for spot, item in profiles.logo_spots(product_id, scene.get("part")).items()
        },
        "lettering": lettering,
    }


def apply_ask(root: Path, slug: str, draft: dict, answer: dict) -> tuple[list[str], list[str]]:
    """Apply the agent's edits to the draft through the board's own checks.

    Returns the layers changed and, for each edit the board refused, why.
    """
    changes = answer.get("changes") or []
    if not isinstance(changes, list):
        raise RunError("The agent's answer was not a list of changes.")
    if len(changes) > 20:
        raise RunError("The agent proposed more than 20 changes at once. Ask for less in one go.")
    scene = draft["scene"]
    palette = board.text_palette(root, slug)
    fonts = board.text_fonts(root, slug)

    def zone(spot: str):
        return board.logo_zone(root, slug, scene.get("shoe", "R"), spot, int(scene["print_px"]))

    applied: list[str] = []
    skipped: list[str] = []
    for item in changes:
        if not isinstance(item, dict):
            skipped.append("One change was not readable.")
            continue
        try:
            if item.get("add_logo"):
                spot = str(item["add_logo"])
                board.add_logo(draft, spot, zone(spot), _logo_path(root, slug))
                name = "logo"
            elif item.get("remove_logo"):
                name = str(item["remove_logo"])
                board.remove_logo(draft, name)
            else:
                name = str(item.get("layer") or "")
                values = item.get("set")
                if not isinstance(values, dict) or not values:
                    raise SystemExit(f"The change to {name or 'a layer'} set nothing.")
                hit = content_rule_hit(str(values.get("text") or ""))
                if hit:
                    raise SystemExit(f'Wording naming "{hit}" breaks the content rule.')
                board.update_layer(draft, name, values, palette, fonts, zone)
            if name not in applied:
                applied.append(name)
        except SystemExit as exc:
            skipped.append(str(exc))
    return applied, skipped


def scene_file(root: Path, layer: dict) -> Path:
    path = Path(str(layer.get("file") or ""))
    file = path if path.is_absolute() else root / path
    if not file.is_file():
        raise RunError(f"Missing image {path}.")
    return file


def check_painting(path: Path) -> None:
    """A painted panel background: a readable PNG with paint in it."""
    try:
        with Image.open(path) as picture:
            if picture.format != "PNG":
                raise RunError(f"{path.name} is not a PNG.")
            image = picture.convert("RGBA")
    except OSError as exc:
        raise RunError(f"{path.name} is not a readable image.") from exc
    if image.getchannel("A").getbbox() is None:
        raise RunError(f"{path.name} is empty.")


def check_cutout(path: Path) -> None:
    """A placed picture is a cut-out: clear at the edges, with some art inside."""
    try:
        with Image.open(path) as picture:
            if picture.format != "PNG":
                raise RunError(f"{path.name} is not a PNG.")
            image = picture.convert("RGBA")
    except OSError as exc:
        raise RunError(f"{path.name} is not a readable image.") from exc
    alpha = image.getchannel("A")
    width, height = image.size
    edge = [alpha.getpixel((x, y)) for x in range(0, width, max(1, width // 40)) for y in (0, height - 1)]
    edge += [alpha.getpixel((x, y)) for y in range(0, height, max(1, height // 40)) for x in (0, width - 1)]
    if sum(1 for value in edge if value > 32) > len(edge) * 0.1:
        raise RunError(f"{path.name} still has a background at its edges. A placed picture is a cut-out.")
    if alpha.getbbox() is None:
        raise RunError(f"{path.name} is empty.")
