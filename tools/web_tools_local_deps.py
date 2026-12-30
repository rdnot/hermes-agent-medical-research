"""Fork: on-demand provisioning for web_extract's ``local`` backend.

The tiered local fetcher (tools/web_tools.py) needs the ``web-local`` extra (curl_cffi, Scrapling
with its [fetchers] browser stack, trafilatura, PyMuPDF and its pure-Python stand-in pypdf) plus
the Chromium build patchright pins.
Neither is a core dependency, so a fresh checkout has none of it and a PM venv rebuild (every
``hermes update`` whose uv.lock changed) drops anything pip-installed by hand.

Both are provisioned here the first time ``extract_backend: local`` is used in a process:

* the extra goes through ``pm.extras.ensure_import`` — PM syncs the venv with the extra
  enabled and records it in its ledger, so every later generation rebuild keeps it (the same
  path the firecrawl / parallel providers use for their SDKs). The packages are then imported
  one by one: PM installs all of them or none, so a single bad one is installed but cannot load
  (PyMuPDF on a clean Windows without the Visual C++ runtime), and must not disable the rest.
  PDFs then go through pypdf;
* Chromium goes through patchright's own installer into playwright's browser root, which lives
  outside the venv, so it survives rebuilds. Under PM that root is PM's tool store itself (PM's
  chromium package exports ``PLAYWRIGHT_BROWSERS_PATH`` = the store), so the installer runs with
  ``PLAYWRIGHT_SKIP_BROWSER_GC=1``: playwright's post-install GC deletes every ``ffmpeg-*`` /
  ``chromium-*`` / ``winldd-*`` dir it does not own, which includes PM's ``ffmpeg-<ver>-<target>``.

Each step runs once per process; a failure logs which package is affected, why, what stops
working and the fix, and the fetcher degrades to whatever tiers are importable (httpx at minimum).
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, Optional

logger = logging.getLogger("tools.web_tools")

EXTRA = "web-local"
MANUAL_HINT = "hermes pm install venv --extra web-local"
# Microsoft's permalink; the x64 package also carries the ARM64 binaries.
VC_REDIST_URL = "https://aka.ms/vc14/vc_redist.x64.exe"
# Tools run in the gateway process, which outlives the chat window: reopening the TUI reattaches to it.
RESTART = "run `hermes gateway restart` (reopening the chat can reattach to the old process)"
CHROMIUM_INSTALL_TIMEOUT_S = 900

_lock = threading.Lock()
_stack_checked = False
_chromium_checked = False


def _load_curl_cffi() -> dict[str, Any]:
    from curl_cffi import requests as curl_requests
    return {"curl_requests": curl_requests}


def _load_scrapling() -> dict[str, Any]:
    from scrapling.fetchers import AsyncStealthySession
    return {"AsyncStealthySession": AsyncStealthySession}


def _load_pymupdf() -> dict[str, Any]:
    import pymupdf as fitz
    return {"fitz": fitz}


def _load_trafilatura() -> dict[str, Any]:
    import trafilatura
    return {"trafilatura": trafilatura}


class _Package(NamedTuple):
    label: str
    module: str
    load: Callable[[], dict[str, Any]]  # the names tools/web_tools.py binds at import
    without_it: str


# Keyed by the availability flag tools/web_tools.py sets at import.
_PACKAGES = {
    "HAS_CURL_CPERF": _Package("curl_cffi", "curl_cffi", _load_curl_cffi,
                               "the fast browser-like fetch is skipped"),
    "HAS_SCRAPLING": _Package("Scrapling", "scrapling", _load_scrapling,
                              "JavaScript, Cloudflare and PubMed/PMC pages may fail"),
    "HAS_PYMUPDF": _Package("PyMuPDF", "pymupdf", _load_pymupdf,
                            "PDF links cannot be read"),
    "HAS_TRAFILATURA": _Package("trafilatura", "trafilatura", _load_trafilatura,
                                "page text keeps menus, CSS and scripts"),
}
STACK_FLAGS = tuple(_PACKAGES)


def stack_present(target_globals: dict[str, Any]) -> bool:
    return all(target_globals.get(flag) for flag in STACK_FLAGS)


def _bind(flags: Iterable[str], target_globals: dict[str, Any]) -> dict[str, Exception]:
    """Import each flag's package on its own and bind the ones that load; {flag: error} for the rest."""
    failures: dict[str, Exception] = {}
    for flag in flags:
        try:
            target_globals.update(_PACKAGES[flag].load())
            target_globals[flag] = True
        except Exception as exc:  # a broken package must not take the others down
            failures[flag] = exc
    return failures


def _pypdf_reads_pdfs(flag: str) -> bool:
    """PyMuPDF is out but nothing is lost: tools/web_tools.py reads PDFs with pypdf instead."""
    return flag == "HAS_PYMUPDF" and importlib.util.find_spec("pypdf") is not None


def _effect(flag: str) -> str:
    if _pypdf_reads_pdfs(flag):
        return "PDF links are read with pypdf instead (same text, slower on long files)"
    return _PACKAGES[flag].without_it


def _absent(flag: str, exc: Exception) -> bool:
    """Not installed at all, as opposed to installed but failing to load."""
    return isinstance(exc, ModuleNotFoundError) and (exc.name or "").partition(".")[0] == _PACKAGES[flag].module


def _vc_runtime_missing() -> bool:
    import ctypes
    try:
        ctypes.WinDLL("msvcp140.dll")
    except OSError:
        return True
    return False


def _load_fix(flag: str, exc: Exception) -> str:
    if flag == "HAS_PYMUPDF" and not _pypdf_reads_pdfs(flag):
        return f"{_install_fix()}. It adds the pypdf reader, which replaces PyMuPDF"
    if sys.platform == "win32" and "DLL load failed" in str(exc):
        cause = ("this Windows has no Microsoft Visual C++ runtime (msvcp140.dll)" if _vc_runtime_missing()
                 else "the usual cause is an outdated Microsoft Visual C++ runtime")
        return f"{cause}; install {VC_REDIST_URL}, then {RESTART}. Reinstalling {EXTRA} does not help"
    return f"resolve that import error, then {RESTART}. {EXTRA} is already installed"


def _install_fix() -> str:
    from pm.environments_adopt import restart_pending
    if (restart_pending() or "").startswith(f"{EXTRA} "):
        return f"{RESTART}; the install succeeded but this process still runs the previous environment"
    return f"run `{MANUAL_HINT}`, then {RESTART}"


def describe_failures(failures: dict[str, Exception], install_error: Optional[Exception] = None) -> str:
    """Which packages do not work, why, what is lost and the fix that applies to that cause."""
    parts = []
    absent = [flag for flag, exc in failures.items() if _absent(flag, exc)]
    if absent:
        packages = [_PACKAGES[flag] for flag in absent]
        reason = f" ({getattr(install_error, 'cause', install_error)})" if install_error else ""
        parts.append(f"{', '.join(p.label for p in packages)} not available{reason}. "
                     f"Effect: {'; '.join(_effect(flag) for flag in absent)}. Fix: {_install_fix()}.")
    for flag, exc in failures.items():
        if flag not in absent:
            parts.append(f"{_PACKAGES[flag].label} is installed but fails to load ({str(exc).rstrip('.')}). "
                         f"Effect: {_effect(flag)}. "
                         f"{'No action needed; optional fix' if _pypdf_reads_pdfs(flag) else 'Fix'}: "
                         f"{_load_fix(flag, exc)}.")
    return " ".join(parts)


def package_problem(flag: str) -> str:
    """The same explanation for one package, for the error of a call that needed it."""
    return describe_failures(_bind([flag], {})) or f"{_PACKAGES[flag].label} is not loaded; {RESTART}."


def ensure_local_fetcher_stack(target_globals: dict[str, Any]) -> bool:
    """Make the ``web-local`` extra importable in *target_globals* (tools.web_tools' namespace),
    installing it through PM on first use. Once per process: a declined prompt, a failed sync, a
    generation that needs a restart or a package that cannot load is reported once, then the
    fetcher runs with the packages that do work."""
    global _stack_checked
    if stack_present(target_globals):
        return True
    with _lock:
        if _stack_checked:
            return stack_present(target_globals)
        _stack_checked = True
        from pm.extras import ensure_import
        install_error: Optional[Exception] = None
        try:
            ensure_import(EXTRA)
        except Exception as exc:  # declined, offline, failed sync, restart needed: run degraded
            install_error = exc
        failures = _bind([flag for flag in STACK_FLAGS if not target_globals.get(flag)], target_globals)
        if not failures:
            logger.info("web-local extra ready: curl_cffi, Scrapling, trafilatura, PyMuPDF")
            return True
        working = [_PACKAGES[flag].label for flag in STACK_FLAGS if flag not in failures]
        logger.warning("web_extract local backend: %d of %d packages work (%s). %s", len(working), len(STACK_FLAGS),
                       ", ".join(working) or "plain httpx only", describe_failures(failures, install_error))
        return False


# ── Chromium for Scrapling's stealth tier ──────────────────────────────────────

def browsers_root() -> Path:
    """Where playwright/patchright resolve browsers: ``PLAYWRIGHT_BROWSERS_PATH`` when set, else the
    per-platform cache dir. ``0`` is playwright's legacy 'inside the package' spelling."""
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env == "0":
        import patchright
        return Path(patchright.__file__).parent / "driver" / "package" / ".local-browsers"
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "ms-playwright"


def required_chromium_revision() -> Optional[str]:
    """The chromium revision the installed patchright driver pins (its browsers.json)."""
    try:
        import patchright
        manifest = Path(patchright.__file__).parent / "driver" / "package" / "browsers.json"
        for browser in json.loads(manifest.read_text(encoding="utf-8-sig")).get("browsers", []):
            if browser.get("name") == "chromium":
                return str(browser["revision"])
    except Exception as exc:  # no patchright, or an unexpected driver layout
        logger.debug("patchright chromium revision unavailable: %s", exc)
    return None


def chromium_installed(root: Path, revision: str) -> bool:
    """playwright's own completeness contract: the revision directory carries INSTALLATION_COMPLETE."""
    return (root / f"chromium-{revision}" / "INSTALLATION_COMPLETE").is_file()


def _run_installer(timeout: float) -> int:
    """``python -m patchright install chromium`` without depending on which interpreter spawned us:
    the driver node binary + cli.js is what that entry point runs."""
    from patchright._impl._driver import compute_driver_executable, get_driver_env
    node, cli = compute_driver_executable()
    # No browser GC: the browser root can be PM's tool store, where the GC deletes PM's ffmpeg.
    env = {**get_driver_env(), "PLAYWRIGHT_SKIP_BROWSER_GC": "1"}
    proc = subprocess.run([str(node), str(cli), "install", "chromium"], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                          check=False)
    if proc.returncode != 0:
        logger.warning("patchright chromium install failed (rc=%s): %s", proc.returncode, (proc.stderr or proc.stdout)[-800:])
    return proc.returncode


def ensure_chromium(timeout: float = CHROMIUM_INSTALL_TIMEOUT_S) -> bool:
    """Download the Chromium build patchright pins if it is missing. Once per process; after a
    patchright pin bump the first local extract fetches the new revision the same way."""
    global _chromium_checked
    revision = required_chromium_revision()
    if revision is None:
        return False
    root = browsers_root()
    if chromium_installed(root, revision):
        return True
    with _lock:
        if _chromium_checked:
            return chromium_installed(root, revision)
        _chromium_checked = True
    logger.warning("Downloading the Chromium build Scrapling needs (revision %s) into %s — first use on this "
                   "machine only; this can take a few minutes.", revision, root)
    try:
        if _run_installer(timeout) == 0 and chromium_installed(root, revision):
            logger.info("Chromium %s ready for Scrapling", revision)
            return True
    except Exception as exc:  # timeout, missing node binary, network
        logger.warning("Chromium download failed: %s", exc)
    logger.warning("Scrapling tier unavailable until Chromium is installed: run `python -m patchright install chromium` "
                   "from the Hermes venv.")
    return False
