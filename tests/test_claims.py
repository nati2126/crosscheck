"""What a port claims about its tests, and reusing an output folder for another library."""
import subprocess
from pathlib import Path

from crosscheck.port import _results, fetch, result_line
from crosscheck.pr import pr_body
from crosscheck.scaffold import PortSpec, render_readme


def test_tested_only_when_tests_ran() -> None:
    spec = PortSpec(name="x", upstream="https://example.com/x")
    assert "| Tested |" not in render_readme(spec) and "(tests not run)" in render_readme(spec)
    assert "| Tested |" in render_readme(spec, results={"Result": "1/1"})


def test_skips_are_in_the_result_and_the_pr(tmp_path: Path) -> None:
    tt = {"passed": 2, "total": 2}
    (tmp_path / "z").mkdir()
    (tmp_path / "z" / "qnxtests.sh").write_text("# skipped a: cmake script\n# skipped b: x\n")
    assert "; 2 skipped" in _results(tmp_path, {"name": "z", "target_tests": tt})["Result"]
    assert _results(tmp_path, {"name": "z", "target_tests": {"passed": 0, "total": 0}}) == {}
    assert "skipped" not in result_line(tt)
    spec = {"upstream": "https://example.com/z", "commit": "v1"}
    assert "2 skipped" in pr_body("z", spec, {"target_tests": tt}, 2)


def _repo(d: Path, tag: str) -> str:
    d.mkdir()
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(d)]
    subprocess.run([*g[:1], "init", "-q", str(d)], check=True)
    for t in (tag, "v2.0.0"):
        (d / "f").write_text(d.name + t)
        subprocess.run([*g, "add", "f"], check=True)
        subprocess.run([*g, "commit", "-q", "--no-gpg-sign", "-m", t], check=True)
        subprocess.run([*g, "tag", t], check=True)
    return d.as_uri()


def test_fetch_does_not_reuse_another_upstream_or_tag(tmp_path: Path) -> None:
    a, b = _repo(tmp_path / "a", "v1.0.0"), _repo(tmp_path / "b", "v1.0.0")
    work = tmp_path / "work"
    work.mkdir()

    def text(src: str, ref: str | None) -> str:
        return (fetch(src, work, ref)[0] / "f").read_text()
    assert text(a, "v1.0.0") == "av1.0.0"
    marker = work / "upstream" / "kept"
    marker.touch()
    assert text(a, "v1.0.0") == "av1.0.0" and marker.exists()  # same library and tag: reused
    assert text(a, None) == "av2.0.0" and not marker.exists()
    assert text(b, "v1.0.0") == "bv1.0.0"
    assert text(b, "HEAD") == "bv2.0.0"
    marker.touch()
    assert text(b, "HEAD") == "bv2.0.0" and marker.exists()
