"""Rules added after the 50-library run: compiler id, programs run on the build host, test
and example code that does not build, and projects' own "could not find" messages."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from crosscheck import fixes as fx
from crosscheck.diagnostics import parse
from crosscheck.kb import KnowledgeBase
from crosscheck.port import _in_test_code
from crosscheck.scaffold import PortSpec


def _cmake_error(file: str, msg: str) -> str:
    return f"CMake Error at {file}:19 (message):\n  {msg}\n\n\n"


@pytest.mark.parametrize("msg, pkg", [
    ("Could not find gflags library.", "gflags"),
    ("Could not find yaml-cpp library.", "yaml-cpp"),
    ('Freetype could not be found. Please ensure that Freetype can be found by CMake',
     "Freetype"),
    ("Boost 1.57.0 or later not found.  Either install system packages", "Boost"),
])
def test_project_find_module_messages_are_missing_packages(msg: str, pkg: str) -> None:
    d = parse(_cmake_error("cmake/FindX.cmake", msg)).errors[0]
    assert (d.kind, d.symbol) == ("missing-package", pkg)


def test_package_config_message_is_not_read_as_a_package_named_a() -> None:
    d = parse(_cmake_error("CMakeLists.txt", 'Could not find a package configuration file '
                           'provided by "Catch2" with any of the following names:')).errors[0]
    assert d.symbol == "Catch2"


def test_compiler_id_chain_accepts_qcc(kb: KnowledgeBase, tmp_path: Path) -> None:
    (tmp_path / "cmake").mkdir()
    f = tmp_path / "cmake" / "check.cmake"
    f.write_text('if ("${CMAKE_CXX_COMPILER_ID}" STREQUAL "Clang")\n  set(C 1)\n'
                 'elseif ("${CMAKE_CXX_COMPILER_ID}" STREQUAL "GNU")\n  set(G 1)\n'
                 'elseif(CMAKE_COMPILER_IS_GNUCXX)\n  set(G 2)\n'
                 'else()\n  message(FATAL_ERROR "Compiler ${CMAKE_CXX_COMPILER_ID} not '
                 'configured")\nendif()\n')
    diags = parse(_cmake_error(str(f), "Compiler QCC not configured")).errors
    fixes, unfixed = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert unfixed == [] and [x.rule_id for x in fixes] == ["qcc-compiler-id"] * 2
    for x in fixes:
        assert fx.apply(x, PortSpec("x"), tmp_path)
    text = f.read_text()
    assert '"${CMAKE_CXX_COMPILER_ID}" MATCHES "^(GNU|QCC)$"' in text
    assert '(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID STREQUAL "QCC")' in text
    assert '"Clang")' in text  # other compilers untouched
    again, _ = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert again == []  # already accepts QCC


def test_post_build_test_run_is_turned_off(kb: KnowledgeBase, tmp_path: Path) -> None:
    (tmp_path / "CMakeLists.txt").write_text(
        'option(JSONCPP_WITH_POST_BUILD_UNITTEST "Run unit-tests as a post build step" ON)\n'
        "add_executable(jsoncpp_test main.cpp)\n")
    log = ("/bin/sh: 1: ../../bin/jsoncpp_test: not found\n"
           "make[3]: *** [src/build.make:131: bin/jsoncpp_test] Error 127\n")
    diags = parse(log).errors
    assert [(d.kind, d.symbol) for d in diags] == [("command-not-found", "jsoncpp_test")]
    fixes, unfixed = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert unfixed == []
    assert [x.setting.value for x in fixes if x.setting] == [
        "-DJSONCPP_WITH_POST_BUILD_UNITTEST=OFF"]


def test_project_tool_run_on_host_is_explained(kb: KnowledgeBase, tmp_path: Path) -> None:
    (tmp_path / "CMakeLists.txt").write_text("add_executable(opencc_dict dict.cpp)\n")
    diags = parse("/bin/sh: 1: /bin/sh: 1: opencc_dict: not found\n").errors
    fixes, unfixed = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert fixes == [] and unfixed[0].rule_id == "build-runs-target-program"


def test_missing_host_tool_names_the_package(kb: KnowledgeBase, tmp_path: Path) -> None:
    log = "FileNotFoundError: [Errno 2] No such file or directory: 'protoc'\n"
    _, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, tmp_path)
    assert unfixed[0].rule_id == "host-tool-missing"
    assert "apt install protobuf-compiler" in unfixed[0].hint


@pytest.mark.parametrize("file, symbol, expected", [
    ("/src/tests/span_tests.cpp", "", True),
    ("lib/libgmock.so", "testing::internal::ParseInt32", True),
    ("lib/libgtest.so", "regexec", True),
    ("/src/examples/ZydisPerfTest.c", "", False),  # examples have their own option
    ("/src/tools/PerfTest.c", "", True),
    ("/src/src/latest.c", "", False),
    ("/src/src/span.cpp", "", False),
    ("cmake/build_environment_check.cmake", "", False),  # "check" is also a test framework
    ("", "", False),
])
def test_errors_in_test_code(file: str, symbol: str, expected: bool) -> None:
    assert _in_test_code(SimpleNamespace(file=file, symbol=symbol)) is expected


def test_example_options(tmp_path: Path) -> None:
    (tmp_path / "CMakeLists.txt").write_text(
        'option(ZYDIS_BUILD_EXAMPLES "Build examples" ON)\n'
        'option(ZYDIS_BUILD_TOOLS "Build tools" ON)\n')
    assert fx.example_options(tmp_path) == ["ZYDIS_BUILD_EXAMPLES"]


def test_sdp_header_error_from_a_test_file() -> None:
    d = SimpleNamespace(file="/q/target/qnx/usr/include/c++/v1/new", symbol="",
                        included_from=("/src/util/env_test.cc:5",))
    assert _in_test_code(d)
    d = SimpleNamespace(file="/q/target/qnx/usr/include/c++/v1/new", symbol="",
                        included_from=("/src/db/db_impl.cc:5",))
    assert not _in_test_code(d)
