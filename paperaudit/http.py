from __future__ import annotations

import gzip
import hashlib
import json
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import utcnow

DEFAULT_UA = (
    "paper-data-audit/0.1 "
    "(transparency audit; +https://github.com/huiihao/paper-data-audit)"
)
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class FetchError(RuntimeError):
    """Raised when an HTTP resource could not be retrieved."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class PayloadTooLarge(FetchError):
    """Raised when a response exceeds an explicitly requested size limit."""

    def __init__(self, message: str, limit: int):
        super().__init__(message)
        self.limit = limit


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """Return a short, single-line excerpt of an HTTP error body."""
    try:
        raw = exc.read(1200)
    except Exception:  # noqa: BLE001 - best-effort diagnostics only
        return ""
    text = raw.decode("utf-8", "replace")
    text = " ".join(text.split())
    return text[:500]


class HttpClient:
    """Small stdlib HTTP client with disk cache and per-host rate limiting.

    Only successful responses (2xx) are cached. Link health checks never use
    the cache so that a stale 200/404 is not reported as current.
    """

    def __init__(
        self,
        cache_dir: Path | str | None = None,
        user_agent: str = DEFAULT_UA,
        timeout: int = 45,
        min_interval: float = 0.25,
        cache_ttl_days: int | None = None,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.user_agent = user_agent
        self.timeout = timeout
        self.min_interval = min_interval
        self.cache_ttl_days = cache_ttl_days
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    # -- cache ---------------------------------------------------------
    def _cache_path(self, url: str) -> Path | None:
        if not self.cache_dir:
            return None
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / key[:2] / key

    def _cache_read(self, path: Path) -> bytes | None:
        if not path.exists():
            return None
        if self.cache_ttl_days is not None:
            age = time.time() - path.stat().st_mtime
            if age > self.cache_ttl_days * 86400:
                return None
        try:
            return path.read_bytes()
        except OSError:
            return None

    def _cache_write(self, path: Path, data: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + f".{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        except OSError:
            pass

    # -- rate limiting --------------------------------------------------
    def _throttle(self, url: str) -> None:
        host = urllib.parse.urlsplit(url).netloc.lower()
        with self._lock:
            now = time.monotonic()
            last = self._last.get(host, 0.0)
            delay = last + self.min_interval - now
            self._last[host] = max(now, last + self.min_interval)
        if delay > 0:
            time.sleep(delay)

    # -- core -----------------------------------------------------------
    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        cache: bool = True,
        retries: int = 2,
        accept: str | None = None,
        max_bytes: int | None = None,
    ) -> bytes:
        cache_path = self._cache_path(url) if cache else None
        if cache_path is not None:
            cached = self._cache_read(cache_path)
            if cached is not None:
                if max_bytes is not None and len(cached) > max_bytes:
                    raise PayloadTooLarge(
                        f"cached response for {url} exceeds {max_bytes} bytes",
                        limit=max_bytes,
                    )
                return cached

        hdrs = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "identity",
            "Accept": accept or "*/*",
        }
        if headers:
            hdrs.update(headers)

        last_error: Exception | None = None
        for attempt in range(retries + 1):
            self._throttle(url)
            req = urllib.request.Request(url, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    length = (resp.headers.get("Content-Length") or "").strip()
                    if (
                        max_bytes is not None
                        and length.isdigit()
                        and int(length) > max_bytes
                    ):
                        raise PayloadTooLarge(
                            f"response for {url} ({length} bytes) exceeds {max_bytes}",
                            limit=max_bytes,
                        )
                    data = (
                        resp.read(max_bytes + 1)
                        if max_bytes is not None
                        else resp.read()
                    )
                    if max_bytes is not None and len(data) > max_bytes:
                        raise PayloadTooLarge(
                            f"response for {url} exceeds {max_bytes} bytes",
                            limit=max_bytes,
                        )
                    if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
                        data = gzip.decompress(data)
                        if max_bytes is not None and len(data) > max_bytes:
                            raise PayloadTooLarge(
                                f"decompressed response for {url} exceeds {max_bytes} bytes",
                                limit=max_bytes,
                            )
                    if cache_path is not None:
                        self._cache_write(cache_path, data)
                    return data
            except PayloadTooLarge:
                raise
            except urllib.error.HTTPError as exc:
                last_error = exc
                status = exc.code
                if status in (429, 500, 502, 503, 504) and attempt < retries:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    wait = float(retry_after) if (retry_after or "").isdigit() else 2.0 ** (attempt + 1)
                    # A large Retry-After means a quota window, not transient
                    # burst throttling; sleeping and retrying would only waste
                    # time and still fail. Surface the upstream explanation.
                    if status == 429 and wait > 120:
                        detail = _error_detail(exc)
                        raise FetchError(
                            f"HTTP {status} for {url}: {detail or 'rate limited'}",
                            status=status,
                        ) from exc
                    time.sleep(min(wait, 30))
                    continue
                detail = _error_detail(exc)
                raise FetchError(
                    f"HTTP {status} for {url}" + (f": {detail}" if detail else ""),
                    status=status,
                ) from exc
            except Exception as exc:  # noqa: BLE001 - network errors vary
                last_error = exc
                if attempt < retries:
                    time.sleep(min(2.0 ** (attempt + 1), 10))
                    continue
                raise FetchError(f"{type(exc).__name__}: {exc} for {url}") from exc

        raise FetchError(f"failed to fetch {url}: {last_error}")

    def get_json(self, url: str, **kwargs: Any) -> Any:
        raw = self.get(url, accept="application/json", **kwargs)
        return json.loads(raw.decode("utf-8"))

    def get_text(self, url: str, **kwargs: Any) -> str:
        raw = self.get(url, **kwargs)
        return raw.decode("utf-8", "ignore")

    # -- link health ----------------------------------------------------
    def check_url(self, url: str, timeout: int = 20) -> dict[str, Any]:
        """Return a link-health record. No cache; GET with a bounded read."""
        result: dict[str, Any] = {
            "url": url,
            "status": "unverified",
            "http_status": None,
            "checked_at": utcnow(),
            "error": None,
        }
        headers = {
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/json,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "identity",
            "Range": "bytes=0-65535",
        }
        self._throttle(url)
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result["http_status"] = resp.status
                resp.read(65536)
            if 200 <= int(result["http_status"]) < 400:
                result["status"] = "reachable"
            else:
                result["status"] = "unverified"
        except urllib.error.HTTPError as exc:
            code = exc.code
            result["http_status"] = code
            if code in (404, 410):
                result["status"] = "broken"
            elif 400 <= code < 500 and code not in (401, 403, 429):
                result["status"] = "broken"
            else:
                result["status"] = "unverified"
            result["error"] = f"HTTP {code}"
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"{type(exc).__name__}: {exc}"
            result["status"] = "unverified"
        return result
