"""Rules and fixes from run 3 of the 50-library batch (ground truth F-023)."""

from __future__ import annotations

from pathlib import Path

from crosscheck import fixes as fx
from crosscheck.diagnostics import parse
from crosscheck.kb import KnowledgeBase
from crosscheck.scaffold import PortSpec

MULTI = "cc: Can't specify -P, -C, -E, -c or -S with -o and have multiple files\n"


def _apply(log: str, kb: KnowledgeBase, root: Path) -> list[str]:
    fixes, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, root)
    assert unfixed == []
    for x in fixes:
        assert fx.apply(x, PortSpec("x"), root)
    return [x.rule_id for x in fixes]


def test_libraries_leave_the_compile_flags(kb: KnowledgeBase, tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text('set (CMAKE_CXX_FLAGS "-Wcast-align -lm -lrt -std=c++17")\n'
                 'set(CMAKE_C_FLAGS "-lm")\n'
                 'add_compile_options(-lang-c++ -Wall)\n'
                 'set(CMAKE_EXE_LINKER_FLAGS "-lm")\n'
                 "target_link_libraries(a -lm)\n")
    assert set(_apply(MULTI, kb, tmp_path)) == {"qcc-driver-option"}
    assert f.read_text() == ('set (CMAKE_CXX_FLAGS "-Wcast-align -std=c++17")\n'
                             'set(CMAKE_C_FLAGS "")\n'
                             'add_compile_options(-lang-c++ -Wall)\n'
                             'set(CMAKE_EXE_LINKER_FLAGS "-lm")\n'
                             "target_link_libraries(a -lm)\n")


def test_a_linker_note_is_not_an_error() -> None:
    log = ("/h/x86_64-pc-nto-qnx8.0.0-ld: warning: /t/crtn.o: missing .note.GNU-stack section "
           "implies executable stack\n/h/x86_64-pc-nto-qnx8.0.0-ld: NOTE: This behaviour is "
           "deprecated and will be removed in a future version of the linker\n")
    assert parse(log).errors == []


def test_unknown_compiler_error_accepts_qcc(kb: KnowledgeBase, tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text('if (MSVC)\nelseif (CMAKE_C_COMPILER_ID STREQUAL "GNU")\n'
                 "  set(COMPILER_IS_GNU 1)\nendif ()\n")
    log = "/b/include/wabt/config.h:108:2: error: #error unknown compiler\n"
    assert _apply(log, kb, tmp_path) == ["qcc-compiler-id"]
    assert 'CMAKE_C_COMPILER_ID MATCHES "^(GNU|QCC)$"' in f.read_text()


def test_absolute_install_variable_stays_relative(kb: KnowledgeBase, tmp_path: Path) -> None:
    f = tmp_path / "CMakeLists.txt"
    f.write_text('    set (${var} "${CMAKE_INSTALL_PREFIX}/${${var}}")\n'
                 'set(DOC "${CMAKE_INSTALL_PREFIX}/doc")\n')
    log = ("CMake Error at cmake_install.cmake:54 (file):\n  file cannot create directory: "
           "/usr/local/lib/cmake/websocketpp.  Maybe need administrative privileges.\n\n\n")
    assert _apply(log, kb, tmp_path) == ["install-absolute-destination"]
    assert f.read_text() == ('    set (${var} "${${var}}")\n'
                             'set(DOC "${CMAKE_INSTALL_PREFIX}/doc")\n')


def test_a_project_that_needs_absolute_paths_is_left_alone(tmp_path: Path) -> None:
    (tmp_path / "CMakeLists.txt").write_text(
        'set(${var} "${CMAKE_INSTALL_PREFIX}/${${var}}")\n'
        'file(RELATIVE_PATH R "${A}" "${B}")\n')
    assert fx.install_prefix_fixes(tmp_path) == []


def test_a_function_hidden_behind_its_struct(kb: KnowledgeBase, tmp_path: Path) -> None:
    inc = tmp_path / "inc"
    (inc / "sys").mkdir(parents=True)
    (inc / "sys" / "stat.h").write_text(
        "struct stat { int st_mode; };\n#if defined(__EXT_POSIX1_198808)\n"
        "extern int stat(const char *__path, struct stat *__buf);\n#endif\n")
    log = ("/w/Common.h:45:28: error: no matching function for call to "
           "'stat::stat(const char*&, stat*)'\n")
    fixes, unfixed = fx.from_diagnostics(parse(log).errors, kb, None, tmp_path,
                                        include_dir=inc)
    assert unfixed == [] and [x.rule_id for x in fixes] == ["strict-mode-hides-posix"]
    # a project's own class with a wrong constructor call is not this
    own = parse("/w/a.cpp:1:1: error: no matching function for call to 'Foo::Foo(int)'\n").errors
    assert fx.from_diagnostics(own, kb, None, tmp_path, include_dir=inc)[0] == []
