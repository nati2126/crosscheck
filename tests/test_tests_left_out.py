"""Tests a port leaves out are shown, and a port without tests never asks for them."""

from __future__ import annotations

import json
from pathlib import Path

from crosscheck.pr import Checkout, workflow
from crosscheck.qnxtests import CTest, render, skipped_tests
from crosscheck.report import write_report
from crosscheck.results import collect, to_markdown
from crosscheck.scaffold import PortSpec, render_readme


def _run(tmp_path: Path) -> Path:
    out = tmp_path / "zlib-ng"
    port = out / "zlib-ng"
    port.mkdir(parents=True)
    script = render([CTest("example", "/b/example", [])], "zlib-ng",
                    [(CTest("CVE-1", "/usr/bin/cmake", []), "runs /usr/bin/cmake, not a test "
                                                            "binary from the build"),
                     (CTest("a::b", "/b/x", []), "DISABLED in CTest")])
    assert skipped_tests(script) == [
        ("CVE-1", "runs /usr/bin/cmake, not a test binary from the build"),
        ("a::b", "DISABLED in CTest")]
    (port / "qnxtests.sh").write_text(script)
    (out / "run.json").write_text(json.dumps({
        "name": "zlib-ng", "ok": True, "port_dir": str(port), "attempts": [], "elapsed_s": 1,
        "target_tests": {"passed": 2, "total": 2, "ok": True, "host": "h", "cases": None}}))
    return out


def test_results_and_report_show_the_skipped_tests(tmp_path: Path) -> None:
    out = _run(tmp_path)
    assert "2/2 programs, 2 skipped" in to_markdown(collect([out]))
    write_report(out)
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "Tests not run on QNX: 2" in html and "CVE-1" in html
    assert "nothing left this machine" not in html and "No AI was asked." in html


def test_a_port_without_tests_never_asks_for_them() -> None:
    md = render_readme(PortSpec("GSL", testing=False))
    assert "BUILD_TESTING" not in md and "qnxtests.sh" not in md and "| Tested |" not in md
    assert "BUILD_TESTING=ON" in render_readme(PortSpec("fmt"))
    src = Checkout("GSL", "microsoft/GSL", "v4")
    assert "BUILD_TESTING" not in workflow("GSL", src, [], patch=False, testing=False)
    assert "BUILD_TESTING" in workflow("GSL", src, [], patch=False)
