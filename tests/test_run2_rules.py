"""Rules and fixes from run 2 of the 50-library batch (ground truth F-022)."""

from __future__ import annotations

import shutil
from pathlib import Path

from crosscheck import deps
from crosscheck import fixes as fx
from crosscheck.diagnostics import parse
from crosscheck.kb import KnowledgeBase
from crosscheck.port import _SKIP
from crosscheck.scaffold import PortSpec

SPTAG = """function(CXX_COMPILER_DUMPVERSION _OUTPUT_VERSION)
  exec_program(${CMAKE_CXX_COMPILER}
    ARGS ${CMAKE_CXX_COMPILER_ARG1} -dumpversion
    OUTPUT_VARIABLE COMPILER_VERSION
  )
  set(${_OUTPUT_VERSION} ${COMPILER_VERSION} PARENT_SCOPE)
endfunction()
execute_process(COMMAND ${CMAKE_CXX_COMPILER} --version OUTPUT_VARIABLE V)
"""


def test_dumpversion_probe_asks_the_gcc_driver(kb: KnowledgeBase, tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text(SPTAG)
    diags = parse("CMake Error at CMakeLists.txt:26 (message):\n  GCC version must be at "
                  "least 5.0!\n\n\n").errors
    fixes, unfixed = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert unfixed == [] and [(x.rule_id, x.line) for x in fixes] == [("qcc-dumpversion", 2)]
    assert fx.apply(fixes[0], PortSpec("x"), tmp_path)
    text = f.read_text()
    assert "exec_program($ENV{QNX_HOST}/usr/bin/nto${CMAKE_SYSTEM_PROCESSOR}-gcc" in text
    assert "COMMAND ${CMAKE_CXX_COMPILER} --version" in text  # not a -dumpversion probe


def test_openmp_gets_qcc_flags_and_the_sdp_libgomp(kb: KnowledgeBase, tmp_path: Path) -> None:
    log = ("CMake Error at /usr/share/cmake-3.28/Modules/FindPackageHandleStandardArgs.cmake:230"
           " (message):\n  Could NOT find OpenMP_C (missing: OpenMP_C_FLAGS "
           "OpenMP_C_LIB_NAMES)\n\n\n")
    d = parse(log).errors[0]
    assert (d.kind, d.symbol) == ("missing-package", "OpenMP_C")
    fixes, unfixed = fx.from_diagnostics([d], kb, None, tmp_path)
    assert unfixed == [] and [x.rule_id for x in fixes] == ["qcc-openmp"]
    spec = PortSpec("x")
    assert fx.apply(fixes[0], spec, tmp_path)
    value = spec.cmake_args[0].value
    assert "-DOpenMP_C_FLAGS=-fopenmp" in value
    assert "-DOpenMP_gomp_LIBRARY=$(QNX_TARGET)/$(CPUVARDIR)/lib/libgomp.so.1" in value


def test_source_folder_named_build_is_copied(tmp_path: Path) -> None:
    """thrift keeps its CMake modules in build/cmake; a real build folder is still skipped."""
    src = tmp_path / "src"
    (src / "build" / "cmake").mkdir(parents=True)
    (src / "build" / "cmake" / "DefineCMakeDefaults.cmake").write_text("set(X 1)\n")
    (src / "out" / "CMakeFiles").mkdir(parents=True)
    (src / ".git").mkdir()
    shutil.copytree(src, tmp_path / "dst", ignore=_SKIP)
    assert (tmp_path / "dst" / "build" / "cmake" / "DefineCMakeDefaults.cmake").is_file()
    assert not (tmp_path / "dst" / "out").exists()
    assert not (tmp_path / "dst" / ".git").exists()


def test_boost_port_without_python_when_the_sdp_has_none(tmp_path: Path) -> None:
    (tmp_path / "usr" / "include").mkdir(parents=True)
    env = {"QNX_TARGET": str(tmp_path)}
    assert deps.port_make_args("boost", env) == ["B2_EXTRA_OPTS=--without-python"]
    assert deps.port_make_args("fmt", env) == []
    (tmp_path / "usr" / "include" / "python3.13").mkdir()  # the port does not use 3.13
    (tmp_path / "usr" / "include" / "python3.13" / "pyconfig.h").write_text("")
    assert deps.port_make_args("boost", env) == ["B2_EXTRA_OPTS=--without-python"]
    (tmp_path / "usr" / "include" / "python3.11").mkdir()
    (tmp_path / "usr" / "include" / "python3.11" / "pyconfig.h").write_text("")
    assert deps.port_make_args("boost", env) == []


def test_a_failed_dependency_is_not_built_again(tmp_path: Path) -> None:
    if not shutil.which("make") or not shutil.which("git"):
        import pytest
        pytest.skip("needs make and git")
    import os
    bf = tmp_path / "build-files"
    cpu = bf / "ports" / "dep" / "nto-x86_64-o"
    cpu.mkdir(parents=True)
    (bf / "ports" / "dep" / "README.md").write_text("git clone https://github.com/x/dep.git\n")
    (cpu / "Makefile").write_text("install:\n\techo once >> $(INSTALL_ROOT_nto)/../tries\n"
                                  "\tfalse\nclean:\n")
    (tmp_path / "dep").mkdir()
    for n in (1, 2):
        port, why = deps.ensure_port("dep", tmp_path / f"stage{n}", dict(os.environ),
                                     tmp_path / f"dep{n}.log", bf)
        assert port == "dep" and "failed" in why
    assert "failed before" in why
    tries = list(tmp_path.rglob("tries"))
    assert len(tries) == 1 and tries[0].read_text() == "once\n"


def test_a_projects_own_openmp_message_gets_the_openmp_rule(kb: KnowledgeBase,
                                                           tmp_path: Path) -> None:
    diags = parse("CMake Error at CMakeLists.txt:112 (message):\n  Could no find openmp!\n\n\n"
                  ).errors
    fixes, unfixed = fx.from_diagnostics(diags, kb, None, tmp_path)
    assert unfixed == [] and [x.rule_id for x in fixes] == ["qcc-openmp"]


def test_march_native_is_dropped(kb: KnowledgeBase, tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text("set(CXX_FLAGS\n -g\n -march=native\n -Wall\n)\n")
    d = parse("cc1plus: error: bad value 'native' for '-march=' switch\n").errors[0]
    assert (d.kind, d.symbol) == ("driver-option", "-march=native")
    fixes, _ = fx.from_diagnostics([d], kb, None, tmp_path)
    assert [(x.rule_id, x.line) for x in fixes] == [("qcc-driver-option", 3)]
    assert fx.apply(fixes[0], PortSpec("x"), tmp_path)
    assert "native" not in f.read_text()


def test_libcxx_include_order_goes_in_the_toolchain(kb: KnowledgeBase, tmp_path: Path) -> None:
    from crosscheck.scaffold import render
    log = ("/sdp/usr/include/c++/v1/cstddef:46:5: error: #error <cstddef> tried including "
           "<stddef.h> but didn't find libc++'s <stddef.h> header.\n")
    fixes, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, tmp_path)
    assert unfixed == [] and [x.rule_id for x in fixes] == ["sdp-include-is-implicit"]
    spec = PortSpec("x")
    assert fx.apply(fixes[0], spec, tmp_path)
    assert not fx.apply(fixes[0], spec, tmp_path)  # once
    tc = render(spec)["qnx.nto.toolchain.cmake"]
    assert tc.startswith("set(QNX TRUE)")
    assert "list(APPEND CMAKE_CXX_IMPLICIT_INCLUDE_DIRECTORIES $ENV{QNX_TARGET}/usr/include)" \
        in tc
    for line in tc.splitlines():  # every line is a comment or a whole CMake command
        assert not line or line.startswith("#") or line.rstrip().endswith(")"), line
    assert render(PortSpec("y"))["qnx.nto.toolchain.cmake"].count("IMPLICIT") == 0


def test_projects_boost_version_message_is_a_missing_package() -> None:
    d = parse("CMake Error at CMakeLists.txt:124 (message):\n  Could not find Boost >= 1.67!"
              "\n\n\n").errors[0]
    assert (d.kind, d.symbol) == ("missing-package", "Boost")


def test_absolute_install_destination_becomes_relative(kb: KnowledgeBase,
                                                       tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text("install(TARGETS a\n  RUNTIME DESTINATION ${CMAKE_INSTALL_PREFIX}/bin\n"
                 '  LIBRARY DESTINATION "${CMAKE_INSTALL_PREFIX}/lib")\n'
                 "install(FILES x DESTINATION ${CMAKE_INSTALL_PREFIX})\n"
                 "install(FILES y DESTINATION ${CMAKE_INSTALL_PREFIX}_extra)\n")
    log = ("CMake Error at cmake_install.cmake:65 (file):\n  file INSTALL cannot copy file "
           '"/w/src/lightgbm" to "/usr/local/bin/lightgbm": Permission denied.\n\n\n')
    fixes, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, tmp_path)
    assert unfixed == [] and {x.rule_id for x in fixes} == {"install-absolute-destination"}
    for x in fixes:
        assert fx.apply(x, PortSpec("x"), tmp_path)
    assert f.read_text() == ("install(TARGETS a\n  RUNTIME DESTINATION bin\n"
                             '  LIBRARY DESTINATION "lib")\n'
                             "install(FILES x DESTINATION .)\n"
                             "install(FILES y DESTINATION ${CMAKE_INSTALL_PREFIX}_extra)\n")


def test_quoted_find_package_components_are_unquoted(kb: KnowledgeBase,
                                                     tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text('set(L "system;thread")\n'
                 'find_package (Boost 1.39.0 COMPONENTS "${L}")\n'
                 'message("COMPONENTS \\"${L}\\"")\n')
    log = ("CMake Error at /w/stage/x86_64/usr/local/lib/cmake/Boost-1.82.0/BoostConfig.cmake:"
           "262 (boost_find_component):\n  boost_find_component Macro invoked with incorrect "
           "arguments for macro named: boost_find_component\n\n\n")
    fixes, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, tmp_path)
    assert unfixed == [] and [(x.rule_id, x.line) for x in fixes] == [
        ("find-package-quoted-components", 2)]
    assert fx.apply(fixes[0], PortSpec("x"), tmp_path)
    assert "find_package (Boost 1.39.0 COMPONENTS ${L})\n" in f.read_text()


def test_scanner_reads_cmake_files_in_a_source_folder_named_build(tmp_path: Path) -> None:
    from crosscheck.scan_cmake import iter_cmake_files
    (tmp_path / "build" / "cmake").mkdir(parents=True)
    (tmp_path / "build" / "cmake" / "Defaults.cmake").write_text("")
    (tmp_path / "out" / "CMakeFiles").mkdir(parents=True)
    (tmp_path / "out" / "x.cmake").write_text("")
    assert [p.name for p in iter_cmake_files(tmp_path)] == ["Defaults.cmake"]


def test_cmake_package_names_map_to_their_ports(tmp_path: Path) -> None:
    for d in ("oneTBB", "eigen", "sqlite", "libzmq", "abseil-cpp", "libpng"):
        (tmp_path / "ports" / d).mkdir(parents=True)
    got = {p: deps.official_port(p, tmp_path)
           for p in ("TBB", "Eigen3", "SQLite3", "ZeroMQ", "absl", "PNG", "nothing")}
    assert got == {"TBB": "oneTBB", "Eigen3": "eigen", "SQLite3": "sqlite", "ZeroMQ": "libzmq",
                   "absl": "abseil-cpp", "PNG": "libpng", "nothing": None}
