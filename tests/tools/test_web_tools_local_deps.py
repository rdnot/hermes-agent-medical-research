"""First-use provisioning of the ``web-local`` extra and its Chromium build (fork).

Contracts: the extra is installed through PM at most once per process and rebinds the fetcher's
module names; one package that cannot load never disables the others, and the warning names it, the
cause, what is lost and a fix that applies to that cause; the Chromium download runs only when the revision patchright pins is absent from
the browser cache, and never twice in one process.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import threading
import types

import pytest

from tools import web_tools_local_deps as deps


def _fake_stack(monkeypatch):
    curl = types.ModuleType("curl_cffi"); curl.requests = types.ModuleType("curl_cffi.requests")
    scr = types.ModuleType("scrapling"); fetchers = types.ModuleType("scrapling.fetchers")
    fetchers.AsyncStealthySession = type("AsyncStealthySession", (), {}); scr.fetchers = fetchers
    for name, mod in {"curl_cffi": curl, "curl_cffi.requests": curl.requests, "scrapling": scr,
                      "scrapling.fetchers": fetchers, "pymupdf": types.ModuleType("pymupdf"),
                      "trafilatura": types.ModuleType("trafilatura")}.items():
        monkeypatch.setitem(sys.modules, name, mod)


def test_stack_install_runs_once_and_rebinds_the_fetcher_namespace(monkeypatch):
    monkeypatch.setattr(deps, "_stack_checked", False)
    _fake_stack(monkeypatch)
    from pm import extras
    calls = []
    monkeypatch.setattr(extras, "ensure_import", lambda extra: calls.append(extra))
    ns = {flag: False for flag in deps.STACK_FLAGS}

    assert deps.ensure_local_fetcher_stack(ns) is True
    assert calls == [deps.EXTRA]
    assert all(ns[flag] for flag in deps.STACK_FLAGS)
    assert ns["AsyncStealthySession"].__name__ == "AsyncStealthySession"

    # Already present (flags true) → PM is not consulted again, with or without the once-guard.
    monkeypatch.setattr(extras, "ensure_import", lambda extra: pytest.fail("ensure_import called twice"))
    assert deps.ensure_local_fetcher_stack(ns) is True


def _cannot_load(monkeypatch, flag, error):
    """The package of *flag* raises *error* on import, as an installed package with a bad DLL does."""
    def _raise():
        raise error
    monkeypatch.setitem(deps._PACKAGES, flag, deps._PACKAGES[flag]._replace(load=_raise))


def _nothing_installed(monkeypatch):
    names = {package.module for package in deps._PACKAGES.values()}
    for loaded in [m for m in sys.modules if m.partition(".")[0] in names]:
        monkeypatch.delitem(sys.modules, loaded)  # a cached submodule would still import
    for name in names:
        monkeypatch.setitem(sys.modules, name, None)  # import raises ModuleNotFoundError(name=name)


def _warning(caplog):
    [record] = [r for r in caplog.records if r.name == "tools.web_tools" and r.levelno == logging.WARNING]
    return record.getMessage()


DLL_ERROR = "DLL load failed while importing _extra: The specified module could not be found"


def test_stack_install_failure_is_reported_once_then_degrades(monkeypatch, caplog):
    monkeypatch.setattr(deps, "_stack_checked", False)
    _nothing_installed(monkeypatch)
    from pm import extras
    calls = []

    def _declined(extra):
        calls.append(extra)
        raise RuntimeError("installation of extra 'web-local' declined")

    monkeypatch.setattr(extras, "ensure_import", _declined)
    ns = {flag: False for flag in deps.STACK_FLAGS}
    assert deps.ensure_local_fetcher_stack(ns) is False
    assert deps.ensure_local_fetcher_stack(ns) is False
    assert calls == [deps.EXTRA], "a declined/failed install must not re-prompt in the same process"
    assert not any(ns[flag] for flag in deps.STACK_FLAGS)
    message = _warning(caplog)
    assert "0 of 4" in message and "declined" in message and deps.MANUAL_HINT in message
    assert "fails to load" not in message


@pytest.mark.parametrize("bound_at_import", [True, False], ids=["later-session", "installing-session"])
@pytest.mark.parametrize("runtime_missing", [True, False])
def test_pymupdf_without_the_vc_runtime_keeps_the_other_fetchers_and_names_the_fix(
        monkeypatch, caplog, bound_at_import, runtime_missing):
    """A clean Windows has no msvcp140.dll: PyMuPDF is installed but cannot load. Telling the user to
    reinstall the extra is wrong (it is installed), and the session that has just installed it must
    still get curl_cffi, Scrapling and trafilatura."""
    monkeypatch.setattr(deps, "_stack_checked", False)
    monkeypatch.setattr(deps.sys, "platform", "win32")
    monkeypatch.setattr(deps, "_vc_runtime_missing", lambda: runtime_missing)
    monkeypatch.setattr(deps, "_pypdf_reads_pdfs", lambda flag: flag == "HAS_PYMUPDF")
    _fake_stack(monkeypatch)
    _cannot_load(monkeypatch, "HAS_PYMUPDF", ImportError(f"{DLL_ERROR}."))
    from pm import extras
    monkeypatch.setattr(extras, "ensure_import", lambda extra: None)
    ns = {flag: bound_at_import and flag != "HAS_PYMUPDF" for flag in deps.STACK_FLAGS}

    assert deps.ensure_local_fetcher_stack(ns) is False
    assert {flag for flag in deps.STACK_FLAGS if not ns[flag]} == {"HAS_PYMUPDF"}
    message = _warning(caplog)
    assert "3 of 4" in message and "PyMuPDF is installed but fails to load" in message and DLL_ERROR in message
    assert "PDF links are read with pypdf instead" in message, "nothing is lost, so do not send the user off to fix it"
    assert "No action needed; optional fix" in message and deps.VC_REDIST_URL in message
    assert "hermes gateway restart" in message, "the tools run in the gateway, not in the chat window"
    assert ("has no Microsoft Visual C++ runtime" in message) is runtime_missing
    assert deps.MANUAL_HINT not in message, "reinstalling an installed extra fixes nothing"


def test_import_error_of_a_dependency_is_not_reported_as_a_missing_package(monkeypatch):
    error = ModuleNotFoundError("No module named 'playwright'", name="playwright")
    message = deps.describe_failures({"HAS_SCRAPLING": error})
    assert "Scrapling is installed but fails to load (No module named 'playwright')" in message
    assert deps.VC_REDIST_URL not in message and deps.MANUAL_HINT not in message


def test_finished_install_that_needs_a_restart_does_not_ask_for_another_install(monkeypatch, caplog):
    monkeypatch.setattr(deps, "_stack_checked", False)
    _nothing_installed(monkeypatch)
    from pm import InstallError, environments_adopt, extras

    def _restart(extra):
        environments_adopt.note_restart_pending(f"{extra} installed (newer generation)")
        raise InstallError("venv", f"{extra} installed; restart Hermes to activate it (newer generation)")

    monkeypatch.setattr(environments_adopt, "_restart_pending", None)
    monkeypatch.setattr(extras, "ensure_import", _restart)
    assert deps.ensure_local_fetcher_stack({flag: False for flag in deps.STACK_FLAGS}) is False
    message = _warning(caplog)
    assert f"Fix: {deps.RESTART}" in message and deps.MANUAL_HINT not in message


def _pdf(*pages):
    """A minimal PDF with one line of text per page."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>",
                    f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return (out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode("latin-1")


@pytest.mark.parametrize("reader", ["pymupdf", "pypdf"])
def test_pdf_link_is_read_with_either_reader(monkeypatch, reader):
    """Without a loadable PyMuPDF the same page-delimited text comes from pypdf, off the event loop."""
    from tools import web_tools
    pytest.importorskip(reader)
    monkeypatch.setattr(web_tools, "HAS_PYMUPDF", reader == "pymupdf")
    if reader == "pymupdf":
        monkeypatch.setitem(sys.modules, "pypdf", None)
    else:
        monkeypatch.setattr(web_tools, "fitz", None, raising=False)
    url, threads = "https://example.org/guideline.pdf", []
    real = web_tools._extract_pdf_text

    async def _raw(_url, _timeout=60):
        return _pdf("Sepsis bundle", "Lactate"), {"content-type": "application/pdf"}, 200, "curl_cffi", url

    monkeypatch.setattr(web_tools, "_fetch_raw", _raw)
    monkeypatch.setattr(web_tools, "_extract_pdf_text",
                        lambda data: threads.append(threading.current_thread()) or real(data))
    result = asyncio.run(web_tools._fetch_and_process_locally(url))
    assert "error" not in result
    assert result["content"].split() == "--- Page 1 --- Sepsis bundle --- Page 2 --- Lactate".split()
    assert (threads == [threading.main_thread()]) is (reader == "pymupdf")


def test_pdf_error_without_any_reader_names_the_install_that_adds_one(monkeypatch):
    from tools import web_tools
    from pm import environments_adopt
    monkeypatch.setattr(environments_adopt, "_restart_pending", None)
    monkeypatch.setattr(web_tools, "HAS_PYMUPDF", False)
    monkeypatch.setitem(sys.modules, "pypdf", None)
    monkeypatch.setattr(deps.sys, "platform", "win32")
    _cannot_load(monkeypatch, "HAS_PYMUPDF", ImportError(DLL_ERROR))
    with pytest.raises(ImportError) as caught:
        web_tools._extract_pdf_text(b"%PDF-1.4")
    message = str(caught.value)
    assert "PDF links cannot be read" in message and deps.MANUAL_HINT in message and "pypdf" in message
    assert "pip install" not in message and "No action needed" not in message


def test_an_install_without_pypdf_is_completed_on_first_use():
    """pypdf is part of what proves the extra: an environment from before it was added gets it."""
    from pm import extras
    assert "pypdf" in extras.ANCHORS[deps.EXTRA]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DLL loader")
def test_vc_runtime_probe_reads_the_windows_loader(monkeypatch):
    import ctypes
    real = ctypes.WinDLL
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: real("kernel32.dll"))
    assert deps._vc_runtime_missing() is False
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: real("msvcp140-not-on-this-pc.dll"))
    assert deps._vc_runtime_missing() is True


def test_chromium_download_only_when_pinned_revision_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(deps, "_chromium_checked", False)
    monkeypatch.setattr(deps, "required_chromium_revision", lambda: "1234")
    monkeypatch.setattr(deps, "browsers_root", lambda: tmp_path)
    runs = []

    def _installer(timeout):
        runs.append(timeout)
        (tmp_path / "chromium-1234").mkdir()
        (tmp_path / "chromium-1234" / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
        return 0

    monkeypatch.setattr(deps, "_run_installer", _installer)
    assert deps.ensure_chromium() is True
    assert runs == [deps.CHROMIUM_INSTALL_TIMEOUT_S]
    assert deps.ensure_chromium() is True and runs == [deps.CHROMIUM_INSTALL_TIMEOUT_S]

    # A different pinned revision (patchright bump) is a fresh download; a present one never is.
    monkeypatch.setattr(deps, "_chromium_checked", False)
    monkeypatch.setattr(deps, "required_chromium_revision", lambda: "1300")
    monkeypatch.setattr(deps, "_run_installer", lambda timeout: runs.append("1300") or 1)
    assert deps.ensure_chromium() is False
    assert runs[-1] == "1300"


def test_chromium_installer_disables_playwright_browser_gc(monkeypatch, tmp_path):
    """The browser root can be PM's tool store; playwright's post-install GC would delete PM's
    ``ffmpeg-<ver>-<target>`` entry there (its name starts with ``ffmpeg-``)."""
    driver = types.ModuleType("patchright._impl._driver")
    driver.compute_driver_executable = lambda: (tmp_path / "node.exe", tmp_path / "cli.js")
    driver.get_driver_env = lambda: {"PATH": "x", "PLAYWRIGHT_BROWSERS_PATH": str(tmp_path)}
    monkeypatch.setitem(sys.modules, "patchright._impl._driver", driver)
    seen = {}

    def _run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(deps.subprocess, "run", _run)
    assert deps._run_installer(5) == 0
    assert seen["cmd"][-2:] == ["install", "chromium"]
    assert seen["env"]["PLAYWRIGHT_SKIP_BROWSER_GC"] == "1"
    assert seen["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path)  # driver env is kept
    assert seen["stdin"] is deps.subprocess.DEVNULL and seen["check"] is False
