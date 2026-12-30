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
* Chromium goes through patchright's own installer into playwright's user cache, which lives
  outside the venv, so it survives rebuilds. A build already present in another root (PM's tool
  store, where earlier versions put it) is used from there. The installer runs with
  ``PLAYWRIGHT_SKIP_BROWSER_GC=1``: playwright's post-install GC deletes every ``ffmpeg-*`` /
  ``chromium-*`` / ``winldd-*`` dir it does not own, and other programs share that cache.
  That installer runs on Node, which aborts when the clock of a virtual machine steps backwards
  (libuv #1633), so on Windows x64 a failed run is followed by PM's own resumable downloader.

Each step runs once per process; a failure logs which package is affected, why, what stops
working and the fix, and the fetcher degrades to whatever tiers are importable (httpx at minimum).
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import zipfile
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
CHROMIUM_CDN = "https://cdn.playwright.dev/builds/cft"  # where patchright's installer gets the same zip

_lock = threading.Lock()
_stack_checked = False
_chromium_checked = False
_BROWSER_PATH_ENV = "SCRAPLING_EXECUTABLE_PATH"  # read by Scrapling only
_browser_path = ""  # what this module put there
_BROWSER_LAYOUTS = ("chrome-win64/chrome.exe", "chrome-linux*/chrome",
                    "chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing")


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

def _pm_store() -> Optional[Path]:
    try:
        from pm.paths import store_root
        return store_root()
    except Exception as exc:  # no PM-managed install
        logger.debug("PM store unavailable: %s", exc)
        return None


def _user_cache() -> Path:
    """playwright's own per-platform browser cache."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "ms-playwright"


def _env_root() -> Optional[Path]:
    """``PLAYWRIGHT_BROWSERS_PATH``. ``0`` is playwright's legacy 'inside the package' spelling."""
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env == "0":
        import patchright
        return Path(patchright.__file__).parent / "driver" / "package" / ".local-browsers"
    return Path(env) if env else None


def browsers_root() -> Path:
    """Where a missing build is downloaded: the directory the user or image chose, else the user cache.
    Never PM's tool store, although PM exports it under the same variable: ``hermes pm gc`` deletes
    what PM did not install, and a gateway started by its login task does not get the variable."""
    env = _env_root()
    return _user_cache() if env is None or env == _pm_store() else env


def _browser_roots() -> list[Path]:
    """Every place a build can already be; earlier versions downloaded into PM's store."""
    return list(dict.fromkeys(root for root in (browsers_root(), _env_root(), _pm_store(), _user_cache()) if root))


def _pinned_chromium() -> dict[str, Any]:
    """The chromium entry of the installed patchright driver's browsers.json ({} without one)."""
    try:
        import patchright
        manifest = Path(patchright.__file__).parent / "driver" / "package" / "browsers.json"
        for browser in json.loads(manifest.read_text(encoding="utf-8-sig")).get("browsers", []):
            if browser.get("name") == "chromium":
                return browser
    except Exception as exc:  # no patchright, or an unexpected driver layout
        logger.debug("patchright chromium revision unavailable: %s", exc)
    return {}


def required_chromium_revision() -> Optional[str]:
    """The chromium revision the installed patchright driver pins."""
    revision = _pinned_chromium().get("revision")
    return str(revision) if revision else None


def chromium_installed(root: Path, revision: str) -> bool:
    """playwright's own completeness contract: the revision directory carries INSTALLATION_COMPLETE."""
    return (root / f"chromium-{revision}" / "INSTALLATION_COMPLETE").is_file()


def _use_installed(revision: str) -> bool:
    """Point Scrapling at a complete build in any root. By path, because patchright looks only where
    ``PLAYWRIGHT_BROWSERS_PATH`` says, and that differs between the ways Hermes is started."""
    global _browser_path
    for root in _browser_roots():
        if not chromium_installed(root, revision):
            continue
        for layout in _BROWSER_LAYOUTS:
            for path in (root / f"chromium-{revision}").glob(layout):
                if os.environ.get(_BROWSER_PATH_ENV, "") in {"", _browser_path}:  # a user's own choice stays
                    os.environ[_BROWSER_PATH_ENV] = _browser_path = str(path)
                return True
    return False


def _run_installer(timeout: float) -> int:
    """``python -m patchright install chromium`` without depending on which interpreter spawned us:
    the driver node binary + cli.js is what that entry point runs."""
    from patchright._impl._driver import compute_driver_executable, get_driver_env
    node, cli = compute_driver_executable()
    # No browser GC: it deletes builds other programs put in the shared cache.
    env = {**get_driver_env(), "PLAYWRIGHT_BROWSERS_PATH": str(browsers_root()), "PLAYWRIGHT_SKIP_BROWSER_GC": "1"}
    proc = subprocess.run([str(node), str(cli), "install", "chromium"], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                          check=False)
    if proc.returncode != 0:
        output = proc.stderr or proc.stdout
        logger.warning("patchright chromium install failed (rc=%s): %s", proc.returncode, output[-800:])
        if "loop->time" in output:
            logger.warning("Node.js aborted because this machine's clock stepped backwards, a known fault of some "
                           "virtual machines (github.com/libuv/libuv/issues/1633). Scrapling drives its browser "
                           "through Node too, so single fetches can still fail until the VM's clock is fixed.")
    return proc.returncode


def _download_without_node(root: Path, revision: str) -> bool:
    """The full Chromium build, which is all Scrapling launches, fetched and unpacked by Python.
    Windows x64 only: the Node abort this works around is specific to libuv on Windows."""
    version = _pinned_chromium().get("browserVersion")
    if sys.platform != "win32" or platform.machine().upper() != "AMD64" or not version:
        return False
    from pm.downloader import Download, Source
    archive = root / f".chromium-{revision}.zip"
    target = root / f"chromium-{revision}"
    logger.warning("Downloading Chromium %s again without Node.js", version)
    try:
        Download([Source(f"{CHROMIUM_CDN}/{version}/win64/chrome-win64.zip", archive)]).run()
        if os.path.lexists(target) and not target.exists():  # a link to a build that is gone
            target.unlink()
        shutil.rmtree(target, ignore_errors=True)  # what an aborted installer unpacked
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target)
        if not (target / "chrome-win64" / "chrome.exe").is_file():
            raise FileNotFoundError("chrome.exe is not in the downloaded archive")
        (target / "INSTALLATION_COMPLETE").touch()  # last: this is what marks the build as usable
    finally:
        archive.unlink(missing_ok=True)
    return True


def ensure_chromium(timeout: float = CHROMIUM_INSTALL_TIMEOUT_S) -> bool:
    """Download the Chromium build patchright pins if it is missing. Once per process; after a
    patchright pin bump the first local extract fetches the new revision the same way."""
    global _chromium_checked
    revision = required_chromium_revision()
    if revision is None:
        return False
    if _use_installed(revision):
        return True
    with _lock:
        if _chromium_checked:
            return _use_installed(revision)
        _chromium_checked = True
    root = browsers_root()
    logger.warning("Downloading the Chromium build Scrapling needs (revision %s) into %s — first use on this "
                   "machine only; this can take a few minutes.", revision, root)
    for attempt in (lambda: _run_installer(timeout) == 0, lambda: _download_without_node(root, revision)):
        try:
            if attempt() and _use_installed(revision):
                logger.info("Chromium %s ready for Scrapling", revision)
                return True
        except Exception as exc:  # timeout, missing node binary, network, bad archive
            logger.warning("Chromium download failed: %s", exc)
    logger.warning("Scrapling cannot run: its Chromium browser is not installed, so JavaScript, Cloudflare and "
                   "PubMed/PMC pages may fail. To try the download again, %s.", RESTART)
    return False
