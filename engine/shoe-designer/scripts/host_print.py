"""Host a print PNG at a public HTTPS URL.

With BLOB_READ_WRITE_TOKEN in the environment or .env, the file goes to the owner's
own Vercel Blob store and nowhere else; remove_hosted() deletes it once Printful has
fetched it. Without that key: catbox first, then litterbox.

Every URL is downloaded and checked against the local file's byte length.
Catbox matching the same bytes can return a URL that stays empty; litterbox
is the fallback. Tests set STEPWEAVE_HOST_HANDLER to a Python file with handle().
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, urlparse

import printful_http

USER_AGENT = "shoe-designer/1.0"
ALLOWED_HOST_SUFFIXES = ("catbox.moe", "public.blob.vercel-storage.com")
BLOB_API = "https://vercel.com/api/blob"
BLOB_API_VERSION = "13"
BLOB_TOKEN_ENV = "BLOB_READ_WRITE_TOKEN"


def _blob_token() -> str:
    printful_http.load_env()
    return os.environ.get(BLOB_TOKEN_ENV, "").strip()


def _blob_request(method: str, path: str, body: bytes, headers: dict[str, str]) -> dict:
    """One call to the Vercel Blob API. The key goes in a header and never in a record."""
    request = urllib.request.Request(
        BLOB_API + path,
        data=body,
        method=method,
        headers={
            "authorization": f"Bearer {_blob_token()}",
            "x-api-version": BLOB_API_VERSION,
            "User-Agent": USER_AGENT,
            **headers,
        },
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        text = response.read().decode("utf-8", errors="replace").strip()
    try:
        answer = json.loads(text) if text else {}
    except ValueError:
        answer = {}
    return answer if isinstance(answer, dict) else {}


def _blob_error(exc: Exception) -> str:
    """Why the store refused, in the store's own words when it gives them."""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = json.loads(exc.read().decode("utf-8", errors="replace"))
            message = (detail.get("error") or {}).get("message") or ""
        except (ValueError, AttributeError, OSError):
            message = ""
        return f"HTTP {exc.code}" + (f": {message[:200]}" if message else "")
    return str(exc)


def _host_on_blob(name: str, data: bytes) -> dict:
    """Upload to the owner's Vercel Blob store. Never falls back to another host."""
    tried: list[dict] = []
    for attempt in range(2):
        try:
            answer = _blob_request(
                "PUT",
                "/?pathname=" + quote("prints/" + name, safe=""),
                data,
                {
                    "x-vercel-blob-access": "public",
                    "x-add-random-suffix": "1",
                    "x-content-type": "image/png",
                    "x-content-length": str(len(data)),
                },
            )
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
            tried.append(
                {"host": "vercel-blob", "url": "", "bytes": 0, "note": f"upload attempt {attempt + 1}: {_blob_error(exc)}"}
            )
            continue
        url = str(answer.get("url") or "")
        if _check(tried, "vercel-blob", url, data):
            return _ok("vercel-blob", url, data, tried)
        if url:
            remove_hosted({"only": {"host": "vercel-blob", "url": url}})
    return {"host": "host failure", "url": "", "url_bytes": 0, "local_bytes": len(data), "hosts_tried": tried}


def remove_hosted(hosts: dict[str, dict]) -> list[str]:
    """Delete the files this run put in the Vercel Blob store. Returns the addresses removed."""
    urls = sorted(
        {
            str(item.get("url"))
            for item in hosts.values()
            if item.get("host") == "vercel-blob" and item.get("url") and not item.get("removed")
        }
    )
    if not urls or not _blob_token():
        return []
    try:
        _blob_request(
            "POST", "/delete", json.dumps({"urls": urls}).encode("utf-8"), {"content-type": "application/json"}
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
        return []
    for item in hosts.values():
        if item.get("url") in urls:
            item["removed"] = True
    return urls


def _handler():
    path = os.environ.get("STEPWEAVE_HOST_HANDLER", "").strip()
    if not path:
        return None
    spec = importlib.util.spec_from_file_location("stepweave_host_fake", path)
    if spec is None or spec.loader is None:
        raise SystemExit("STEPWEAVE_HOST_HANDLER is not a Python file.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _retry_s() -> float:
    try:
        return max(0.0, float(os.environ.get("STEPWEAVE_HOST_RETRY_S", "10")))
    except ValueError:
        return 10.0


def _multipart(url: str, fields: dict[str, str], filename: str, data: bytes) -> str:
    boundary = uuid.uuid4().hex
    body = b""
    for key, value in fields.items():
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n"
        ).encode("utf-8")
    body += (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"fileToUpload\"; "
        f"filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n"
    ).encode("utf-8")
    body += data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read().decode("utf-8", errors="replace").strip()


def allowed_host_url(url: str) -> bool:
    """Only catbox / litterbox and Vercel Blob HTTPS URLs are downloaded for the byte check."""
    if not str(url).startswith("https://"):
        return False
    host = (urlparse(url).hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def download_bytes(url: str) -> bytes:
    if not allowed_host_url(url):
        raise ValueError("That host is not on the upload allowlist.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read()


def _check(tried: list[dict], host: str, url: str, local: bytes, note: str = "") -> bool:
    if not allowed_host_url(url):
        tried.append({"host": host, "url": url, "bytes": 0, "note": "host not allowlisted"})
        return False
    try:
        body = download_bytes(url)
        n = len(body)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        n = 0
        note = (note + " " if note else "") + f"download failed: {exc}"
        body = b""
    tried.append({"host": host, "url": url, "bytes": n, "note": note.strip()})
    return n == len(local) and n > 0


def host_file(path: Path, filename: str | None = None) -> dict:
    """Upload path. Returns host, url, lengths, and every attempt. url is empty on failure."""
    data = path.read_bytes()
    if not data:
        raise SystemExit(f"{path.name} is empty, so it cannot be hosted.")
    name = filename or path.name
    fake = _handler()
    if fake is not None:
        result = fake.handle(str(path), name, data)
        if not isinstance(result, dict):
            raise SystemExit("The host handler must return an object.")
        return result
    if _blob_token():
        return _host_on_blob(name, data)
    tried: list[dict] = []
    url = ""
    for attempt in range(2):
        try:
            url = _multipart("https://catbox.moe/user/api.php", {"reqtype": "fileupload"}, name, data)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
            url = ""
            tried.append({"host": "catbox", "url": "", "bytes": 0, "note": f"upload attempt {attempt + 1}: {exc}"})
            continue
        if url.startswith("https://"):
            break
        tried.append(
            {"host": "catbox", "url": url, "bytes": 0, "note": f"upload attempt {attempt + 1} returned no URL"}
        )
    if url.startswith("https://"):
        if _check(tried, "catbox", url, data):
            return _ok("catbox", url, data, tried)
        wait = _retry_s()
        for index in range(2):
            if wait:
                time.sleep(wait)
            if _check(tried, "catbox", url, data, f"re-download {index + 1} after {wait:g} s"):
                return _ok("catbox", url, data, tried)
    litter = ""
    try:
        litter = _multipart(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            {"reqtype": "fileupload", "time": "72h"},
            name,
            data,
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        tried.append({"host": "litterbox", "url": "", "bytes": 0, "note": f"upload failed: {exc}"})
    if litter.startswith("https://") and _check(tried, "litterbox", litter, data):
        return _ok("litterbox", litter, data, tried)
    if litter and not litter.startswith("https://"):
        tried.append({"host": "litterbox", "url": litter, "bytes": 0, "note": "upload returned no URL"})
    # Catbox gives the same address to the same bytes. When that address stays empty, the same
    # picture saved again with a note in it is new bytes, and gets a new address.
    fresh = _fresh_copy(data)
    if fresh is not None:
        try:
            again = _multipart("https://catbox.moe/user/api.php", {"reqtype": "fileupload"}, name, fresh)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
            again = ""
            tried.append({"host": "catbox", "url": "", "bytes": 0, "note": f"fresh copy upload failed: {exc}"})
        if again.startswith("https://"):
            if _check(tried, "catbox", again, fresh, "fresh copy of the same picture"):
                return _ok("catbox", again, fresh, tried)
        else:
            tried.append(
                {
                    "host": "catbox",
                    "url": "",
                    "bytes": 0,
                    "note": f"fresh copy upload answered: {again[:200] or 'nothing'}",
                }
            )
    return {
        "host": "host failure",
        "url": "",
        "url_bytes": 0,
        "local_bytes": len(data),
        "hosts_tried": tried,
    }


def _fresh_copy(data: bytes) -> bytes | None:
    """The same PNG pixels with a text note added, so the file's bytes differ. None when it is not a PNG."""
    from io import BytesIO

    from PIL import Image, PngImagePlugin

    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG":
                return None
            note = PngImagePlugin.PngInfo()
            note.add_text("stepweave-upload", uuid.uuid4().hex)
            out = BytesIO()
            image.save(out, "PNG", pnginfo=note, dpi=image.info.get("dpi") or (150, 150))
            return out.getvalue()
    except OSError:
        return None


def _ok(host: str, url: str, data: bytes, tried: list[dict]) -> dict:
    return {
        "host": host,
        "url": url,
        "url_bytes": tried[-1]["bytes"] if tried else len(data),
        "local_bytes": len(data),
        "hosts_tried": tried,
    }


def write_all(path: Path, hosts: dict[str, dict]) -> None:
    """One record per print file, keyed by its role."""
    path.write_text(json.dumps(hosts, indent=2), encoding="utf-8")


def write_hosts(path: Path, right: dict, left: dict) -> None:
    path.write_text(json.dumps({"right_quarter": right, "left_quarter": left}, indent=2), encoding="utf-8")
