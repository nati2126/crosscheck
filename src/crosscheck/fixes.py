"""Rule-based fixes: from scan findings and build diagnostics to concrete, safe changes.

Two kinds of fix:
  port    a setting in the port's common.mk (link flag, CMake -D value); no source change
  source  a one-line edit in the project's source tree; collected into patches/qnx.patch

Every fix names the knowledge-base rule (and so the cited source) that justifies it.
Anything without a safe rule is returned as "unfixed" for the AI loop or a human.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cpp_text import guard_frames
from .diagnostics import Diagnostic
from .facts import declaring_headers
from .kb import KnowledgeBase
from .models import Finding
from .scaffold import PortSpec, Setting
from .scan_cmake import iter_cmake_files, parse_commands
from .sdp_index import SdpIndex

LIBC_ONLY = {"pthread", "rt", "dl"}
# libraries a project links unconditionally on Unix that QNX's ports do not provide, and
# that the project works without
OPTIONAL_ABSENT = {"subunit": "the official QNX check port is built without subunit; Check "
                              "runs tests without it"}
_LINK_CMDS = {"target_link_libraries", "link_libraries"}


@dataclass(frozen=True)
class Fix:
    rule_id: str
    kind: str  # port | source
    title: str  # what changes, one line
    reason: str  # why, one line (QNX behavior)
    setting: Setting | None = None  # port fixes
    field: str = ""  # port fixes: "ldflags" | "cmake_args"
    path: str = ""  # source fixes: relative to the source root
    line: int = 0  # 1-based
    old: str = ""
    new: str = ""

    def key(self) -> tuple[str, ...]:
        if self.kind == "port" and self.setting:
            return ("port", self.field, self.setting.value)
        return ("source", self.path, str(self.line), self.old)


@dataclass(frozen=True)
class Unfixed:
    diagnostic: Diagnostic
    rule_id: str  # knowledge-base rule that explains it, or ""
    hint: str


def _src(kb: KnowledgeBase, rule_id: str) -> str:
    srcs = kb.rule(rule_id).sources if rule_id in kb.rules else ()
    for s in srcs:
        url = kb.sources[s].url
        if not url.startswith("http"):
            return url
    return kb.sources[srcs[0]].url if srcs else ""


# ---- from scan findings (before the first build) -----------------------------------------
def from_findings(findings: Iterable[Finding], kb: KnowledgeBase, root: Path) -> list[Fix]:
    out: dict[tuple[str, ...], Fix] = {}

    def add(f: Fix | None) -> None:
        if f is not None:
            out.setdefault(f.key(), f)

    for f in findings:
        if f.guard != "none":
            continue
        if f.rule_id == "cmake-check-needs-libsocket" and f.area == "lib":
            add(Fix("cmake-check-needs-libsocket", "port",
                    "pass -DCMAKE_REQUIRED_LIBRARIES=socket",
                    f"{f.name} is in libsocket: without it CMake's check fails and the "
                    "feature is silently disabled",
                    Setting("-DCMAKE_REQUIRED_LIBRARIES=socket",
                            "sendmsg, recvmsg, socketpair, getpeereid... are in libsocket; "
                            "without it CMake's checks fail and features are silently "
                            "disabled", "cmake-check-needs-libsocket",
                            _src(kb, "cmake-check-needs-libsocket")),
                    field="cmake_args"))
        elif f.rule_id == "nonstandard-sys-headers" and f.kind == "include":
            new = kb.rule(f.rule_id).header_map.get(f.name)
            if new:
                add(_include_fix(root, f.path, f.line, f.name, new, f.rule_id))
        elif f.rule_id == "cmake-check-header-layout":
            add(_header_layout_fix(root, f))
    for bf in bsd_sockaddr_len_fixes(root):  # builds fine, fails at run time: fix up front
        add(bf)
    return list(out.values())


def _read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(keepends=True)


def _include_fix(root: Path, rel: str, line: int, old_h: str, new_h: str,
                 rule_id: str) -> Fix | None:
    p = root / rel
    if not p.is_file():
        return None
    lines = _read_lines(p)
    if not 0 < line <= len(lines):
        return None
    text = lines[line - 1]
    m = re.search(r"#\s*include\s*[<\"]" + re.escape(old_h) + r"[>\"]", text)
    if not m:
        return None
    old = m.group(0)
    new = old.replace(old_h, new_h)
    return Fix(rule_id, "source", f"include <{new_h}> instead of <{old_h}>",
               f"QNX has no <{old_h}>; <{new_h}> is the standard header", path=rel, line=line,
               old=old, new=new)


def _header_layout_fix(root: Path, f: Finding) -> Fix | None:
    hdrs = f.name.split(" in ", 1)[1] if " in " in f.name else ""
    if not hdrs:
        return None
    p = root / f.path
    if not p.is_file():
        return None
    lines = _read_lines(p)
    if not 0 < f.line <= len(lines):
        return None
    text = lines[f.line - 1]
    m = re.search(r'(?<![\w/;."])"?' + re.escape(hdrs) + r'"?(?![\w/;."])', text)
    if not m or "AF_INET6" not in text:
        return None
    return Fix("cmake-check-header-layout", "source",
               "look for AF_INET6 in <sys/socket.h> too",
               "QNX defines AF_INET6 in <sys/socket.h> only, so the check failed and IPv6 "
               "was silently disabled", path=f.path, line=f.line, old=m.group(0),
               new=f'"sys/socket.h;{hdrs}"')


# ---- from build diagnostics ------------------------------------------------------------
def rel_in_root(root: Path, file: str) -> str | None:
    if not file:
        return None
    p = Path(file)
    try:
        if p.is_absolute():
            return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None
    if (root / p).is_file():
        return p.as_posix()
    hits = [q for q in root.rglob(p.name) if q.as_posix().endswith("/" + p.as_posix())]
    return hits[0].relative_to(root).as_posix() if len(hits) == 1 else None


def _link_rule_for(kb: KnowledgeBase, flag: str) -> str:
    for r in kb.rules.values():
        if r.link == flag:
            return r.id
    return "link-sdp-library"


def _lib_token(lib: str) -> re.Pattern[str]:
    """A bare `lib` / `-llib` link item (not part of a word, variable or generator expr)."""
    return re.compile(rf"(?<![\w${{:<>-])(-l)?{re.escape(lib)}(?![\w}}:>])")


def _is_link_list(c: Any) -> bool:
    """target_link_libraries(...), or set()/list(APPEND) of a project link-list variable
    such as LIBS or LIBS_SYSTEM (not CMake's own CMAKE_REQUIRED_LIBRARIES etc.)."""
    if c.name in _LINK_CMDS:
        return True
    if c.name == "set" and c.args:
        var = c.args[0]
    elif c.name == "list" and len(c.args) > 1 and c.args[0].upper() == "APPEND":
        var = c.args[1]
    else:
        return False
    return "LIB" in var.upper() and not var.upper().startswith("CMAKE_")


def _seed_only_env() -> Any:
    """QNX target facts only (CMAKE_SYSTEM_NAME, UNIX, APPLE, ...). Every project variable
    is unknown, not undefined: open62541 sets UA_ARCHITECTURE=posix itself, so
    if("${UA_ARCHITECTURE}" STREQUAL "posix") must not count as false."""
    from .configure import Env, target_seed

    class SeedOnly(Env):
        def lookup(self, name: str) -> Any:
            return self.values.get(name)  # None = unknown

    return SeedOnly(target_seed())


def _libc_only_fixes(root: Path, lib: str, rule_id: str = "link-libc-only",
                     reason: str = "") -> list[Fix]:
    """Wrap a bare pthread/rt/dl in link lists so it is not used on QNX."""
    from .configure import eval_conds
    out = []
    tok_re = _lib_token(lib)
    qnx = _seed_only_env()
    for f in iter_cmake_files(root):
        text = f.read_text(encoding="utf-8", errors="replace")
        if lib not in text:
            continue
        lines = text.splitlines()
        rel = f.relative_to(root).as_posix()
        for c in parse_commands(text):
            if not _is_link_list(c) or not any(a in (lib, f"-l{lib}") for a in c.args):
                continue
            if eval_conds(c.conds, qnx) is False:
                continue  # e.g. if(CMAKE_SYSTEM_NAME MATCHES "Linux"): never runs on QNX
            # the token may sit on a continuation line: search the command's lines
            for ln in range(c.line, min(len(lines), c.line + 30) + 1):
                m = tok_re.search(lines[ln - 1])
                if m:
                    tok = m.group(0)
                    out.append(Fix(rule_id, "source", f"do not link {tok} on QNX",
                                   reason or f"QNX has no lib{lib}: its functions are in "
                                   f"libc ('cannot find -l{lib}')", path=rel, line=ln, old=tok,
                                   new=f"$<$<NOT:$<PLATFORM_ID:QNX>>:{tok}>"))
                    break
                if ")" in lines[ln - 1]:
                    break
    return out


def _after_includes(root: Path, rel: str, block: str, rule_id: str, title: str,
                    reason: str, sym: str = "") -> Fix | None:
    """Insert `block` right after an #include (one-line edit of that line): the last one
    before the first use of `sym` that is active wherever that use is (not the one inside
    `#if defined(SHA1_TEST)` at the end of the file)."""
    lines = _read_lines(root / rel)
    if block in "".join(lines):
        return None  # already there
    inc = [i for i, ln in enumerate(lines) if re.match(r"\s*#\s*include\b", ln)]
    if sym:
        use = next((i for i, ln in enumerate(lines)
                    if re.search(rf"\b{re.escape(sym)}\b", ln)
                    and not re.match(r"\s*(?:#|//|/?\*)", ln)), None)
        if use is not None:
            frames = guard_frames("".join(lines).replace("\r", ""))
            at_use = frames[use] if use < len(frames) else ()
            inc = [i for i in inc if i < use and i < len(frames)
                   and at_use[:len(frames[i])] == frames[i]]
    if not inc:
        return None
    i = inc[-1]
    old = lines[i].rstrip("\r\n")
    return Fix(rule_id, "source", title, reason, path=rel, line=i + 1, old=old,
               new=f"{old}\n{block}")


def _optional_flag_fix(root: Path, rel: str, flag: str) -> Fix | None:
    """`#define FLAG 0` under #ifndef."""
    return _after_includes(
        root, rel, f"#ifndef {flag}\n#define {flag} 0 /* not on QNX; only an optimization "
        "hint */\n#endif", "optional-flag", f"define {flag} as 0 when missing",
        f"QNX has no {flag}; it is only a hint, so 0 keeps the behavior correct", flag)


# Same approach as glibc's own macros: a gcc statement expression, so the copy is on the
# caller's stack (released on return, exactly like strdupa). qcc is gcc 12.
ALLOCA_DUP_SHIM = """\
#if defined(__QNX__) && !defined(strdupa)
#include <string.h>
#define strdupa(s) (__extension__({ const char *pp_s_ = (s); \\
    size_t pp_n_ = strlen(pp_s_) + 1; \\
    (char *)memcpy(__builtin_alloca(pp_n_), pp_s_, pp_n_); }))
#define strndupa(s, n) (__extension__({ const char *pp_s_ = (s); \\
    size_t pp_n_ = strnlen(pp_s_, (n)); char *pp_d_ = (char *)__builtin_alloca(pp_n_ + 1); \\
    pp_d_[pp_n_] = '\\0'; (char *)memcpy(pp_d_, pp_s_, pp_n_); }))
#endif"""


def _qnx_header_fix(root: Path, rel: str, sym: str, include_dir: Path | None) -> Fix | None:
    """`sym` is used without a declaration, but the QNX SDP declares it in one header:
    include that header on QNX. Only for a single unambiguous public header."""
    if include_dir is None or not re.fullmatch(r"\w+", sym):
        return None
    c_file = rel.endswith(".c")
    hits = [h for h in declaring_headers(sym, include_dir, limit=4)
            if not h[0].startswith(("_", "c++/", "bits/"))
            and (h[0].endswith(".h") or not c_file)]  # no C++ header for a C file
    if len({h[0] for h in hits}) != 1:
        return None
    hdr, conds, _ = hits[0]
    text = "".join(_read_lines(root / rel))
    if re.search(rf"^\s*#\s*include\s*[<\"]{re.escape(hdr)}[>\"]", text, re.M):
        return None  # included already: something else hides it (see _qnx_source_fix)
    gate = f" (declared when {' && '.join(conds)})" if conds else ""
    return _after_includes(root, rel, f"#if defined(__QNX__)\n#include <{hdr}>\n#endif",
                           "qnx-header", f"include <{hdr}> for {sym} on QNX",
                           f"QNX declares {sym} in <{hdr}>{gate}", sym)


_SRC_EXT = (".c", ".cc", ".cpp", ".cxx")


def _callers(root: Path, sym: str, limit: int = 20) -> list[str]:
    """Source files (relative) that call `sym`."""
    pat = re.compile(rf"\b{re.escape(sym)}\s*\(")
    out = []
    for p in sorted(root.rglob("*")):
        if (p.suffix in _SRC_EXT and p.is_file() and ".git" not in p.parts
                and pat.search(p.read_text(encoding="utf-8", errors="replace"))):
            out.append(p.relative_to(root).as_posix())
            if len(out) >= limit:
                break
    return out


def _qnx_source_fix(sym: str, include_dir: Path | None, kb: KnowledgeBase,
                    function: bool = False) -> Fix | None:
    """`sym` is undeclared, but QNX declares it behind an __EXT_* gate: the build uses a
    strict mode (-std=c++17, -std=c99, ...) in which QNX headers hide POSIX. Define
    _QNX_SOURCE, as most official QNX ports do (F-013)."""
    if include_dir is None or not re.fullmatch(r"\w+", sym):
        return None
    for hdr, conds, _ in declaring_headers(sym, include_dir, limit=3, function=function):
        if any("__EXT_" in c for c in conds):
            rid = "strict-mode-hides-posix"
            return Fix(rid, "port", "define _QNX_SOURCE",
                       f"{sym} is declared in <{hdr}> only when {' && '.join(conds)}",
                       Setting("-D_QNX_SOURCE",
                               "a strict -std= mode hides POSIX declarations in QNX headers",
                               rid, _src(kb, rid)), field="cflags")
    return None


def _header_or_source(root: Path, sym: str, include_dir: Path | None,
                      kb: KnowledgeBase) -> list[Fix]:
    """A function that failed to link after an implicit declaration: include its QNX header
    in every file that calls it; once all do, the remaining cause is a strict mode."""
    hfxs = [h for rel in _callers(root, sym)
            if (h := _qnx_header_fix(root, rel, sym, include_dir))]
    if hfxs:
        return hfxs
    qfx = _qnx_source_fix(sym, include_dir, kb)
    return [qfx] if qfx else []


_HOST_DISCOVERY = re.compile(r"(Catch|GoogleTest)AddTests\.cmake$")
_DUMPMACHINE = re.compile(r"\$\{CMAKE_(?:C|CXX)_COMPILER\}(\s+-dumpmachine)")
QNX_GCC = "$ENV{QNX_HOST}/usr/bin/nto${CMAKE_SYSTEM_PROCESSOR}-gcc"


_BSD_MACROS = re.compile(r"\b(?:BSD|__APPLE__|__MACH__|__FreeBSD__|__NetBSD__|__OpenBSD__|"
                         r"__DragonFly__|__BSD_VISIBLE)\b")
_QNX_MACROS = re.compile(r"\b__QNX(?:NTO)?__\b")
_SA_LEN = re.compile(r"\b(?:sin|sin6|sa|sun|ss)_len\b")
_PP = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
_C_EXT = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".inl"}


def _with_qnx(directive: str, cond: str) -> str | None:
    """The guard with `|| defined(__QNX__)` added, or None if it is not a plain positive
    test (negations, continuation lines)."""
    body, sep, comment = cond.partition("//")
    if not sep:
        body, sep, comment = cond.partition("/*")
    if "!" in body or body.rstrip().endswith("\\"):
        return None
    body = body.strip()
    expr = f"defined({body})" if directive == "ifdef" else f"({body})" if "||" in body \
        and "&&" in body else body
    keep = f" {sep}{comment}" if sep else ""
    return f"#{'if' if directive == 'ifdef' else directive} {expr} || defined(__QNX__){keep}"


def bsd_sockaddr_len_fixes(root: Path) -> list[Fix]:
    """Code that sets sin_len/sa_len/... only `#if defined(__APPLE__) || defined(BSD)`: QNX's
    sockaddr has these fields too (BSD-derived stack) and getsockname() fills them, but QNX
    defines neither macro. It builds, then byte-wise address compares fail at run time
    (sockpp: `127.0.0.1:12345 == 127.0.0.1:12345` is false)."""
    out: list[Fix] = []
    for p in sorted(root.rglob("*")):
        if p.suffix not in _C_EXT or ".git" in p.parts or not p.is_file():
            continue
        lines = _read_lines(p)
        if not _SA_LEN.search("".join(lines)):
            continue
        stack: list[tuple[int, str, str, bool]] = []  # (line, directive, cond, uses sa_len)
        for i, ln in enumerate(lines, 1):
            m = _PP.match(ln)
            if not m:
                if stack and _SA_LEN.search(ln):
                    stack[-1] = (*stack[-1][:3], True)
                continue
            d, cond = m.group(1), m.group(2)
            if d in ("else", "elif", "endif") and stack:
                at, d0, c0, used = stack.pop()
                if used and d0 in ("if", "ifdef", "elif") and _BSD_MACROS.search(c0) \
                        and not _QNX_MACROS.search(c0) and (new := _with_qnx(d0, c0)):
                    old = lines[at - 1].rstrip("\r\n")
                    out.append(Fix("bsd-sockaddr-len", "source",
                                   "set the sockaddr length field on QNX too",
                                   "QNX's sockaddr has sin_len/sa_len like BSD, but QNX "
                                   "defines neither BSD nor __APPLE__",
                                   path=p.relative_to(root).as_posix(), line=at,
                                   old=old.strip(), new=new))
            if d in ("if", "ifdef", "ifndef", "elif"):
                stack.append((i, d, cond, False))
            elif d == "else":
                stack.append((i, "else", "", False))
    return out


def _dumpmachine_fixes(root: Path) -> list[Fix]:
    """qcc does not answer -dumpmachine (rc=1, no output); the gcc driver it wraps does
    (x86_64-pc-nto-qnx8.0.0). Point such probes at that driver."""
    out = []
    for f in iter_cmake_files(root):
        rel = f.relative_to(root).as_posix()
        for i, ln in enumerate(_read_lines(f), 1):
            if m := _DUMPMACHINE.search(ln):
                out.append(Fix("qcc-dumpmachine", "source", "ask the gcc driver for the target "
                               "triplet", "qcc does not support -dumpmachine",
                               path=rel, line=i, old=m.group(0),
                               new=QNX_GCC + m.group(1)))
    return out


OPENMP_ARGS = " ".join(f"-D{k}={v}" for k, v in (
    ("OpenMP_C_FLAGS", "-fopenmp"), ("OpenMP_CXX_FLAGS", "-fopenmp"),
    ("OpenMP_C_LIB_NAMES", "gomp"), ("OpenMP_CXX_LIB_NAMES", "gomp"),
    ("OpenMP_gomp_LIBRARY", "$(QNX_TARGET)/$(CPUVARDIR)/lib/libgomp.so.1")))
_INSTALL_TO_HOST = re.compile(r"cannot (?:(?:copy file|make directory) .* \"|create directory: )"
                              r"/usr/local[/\"]")
# the CMake wiki's idiom for config packages: set(${var} "${CMAKE_INSTALL_PREFIX}/${${var}}")
_ABS_VAR = re.compile(r"(?P<s>\bset\s*\(\s*\$\{\w+\}\s+\"?)\$\{CMAKE_INSTALL_PREFIX\}"
                      r"/(?P<v>\$\{\$\{\w+\}\})", re.I)
# C++: struct stat is declared but the function is hidden, so the call names the constructor
_HIDDEN_FUNCTION = re.compile(r"no matching function for call to .(?P<s>\w+)::(?P=s)\(")
_ABS_DESTINATION = re.compile(r"(?P<d>DESTINATION\s+\"?)\$\{CMAKE_INSTALL_PREFIX\}"
                              r"(?P<s>/|(?=[\s\")]|$))")


def install_prefix_fixes(root: Path) -> list[Fix]:
    """`install(... DESTINATION ${CMAKE_INSTALL_PREFIX}/bin)` is an absolute path, which
    CMAKE_STAGING_PREFIX does not redirect: the install writes to the build host's
    /usr/local (LightGBM). A relative DESTINATION means the same under the prefix."""
    out = []
    files = [(f, _read_lines(f)) for f in iter_cmake_files(root)]
    needs_absolute = any("RELATIVE_PATH" in ln for _, lines in files for ln in lines)
    for f, lines in files:
        rel = f.relative_to(root).as_posix()
        for i, ln in enumerate(lines, 1):
            for m in _ABS_DESTINATION.finditer(ln):  # ${CMAKE_INSTALL_PREFIX}/bin -> bin
                new = m.group("d") + ("" if m.group("s") else ".")  # the prefix itself -> .
                out.append(Fix("install-absolute-destination", "source",
                               "install relative to the prefix",
                               "an absolute DESTINATION ignores CMAKE_STAGING_PREFIX and "
                               "writes to the build host's /usr/local",
                               path=rel, line=i, old=m.group(0), new=new))
            if needs_absolute:  # file(RELATIVE_PATH) takes absolute paths only
                continue
            for m in _ABS_VAR.finditer(ln):
                out.append(Fix("install-absolute-destination", "source",
                               "install relative to the prefix",
                               "an absolute install path ignores CMAKE_STAGING_PREFIX and "
                               "writes to the build host's /usr/local",
                               path=rel, line=i, old=m.group(0),
                               new=m.group("s") + m.group("v")))
    return out


_QUOTED_COMPONENTS = re.compile(r"(?P<k>\bCOMPONENTS\s+)\"(?P<v>\$\{\w+\})\"")
_MACRO_ARGS = re.compile(r"Macro invoked with incorrect arguments")


def quoted_components_fixes(root: Path) -> list[Fix]:
    """`find_package(Boost COMPONENTS "${LIBS}")` passes the whole list as one component.
    CMake's old FindBoost module split it, but BoostConfig.cmake (Boost >= 1.70) reads
    Boost_FIND_REQUIRED_<component> for each item and finds nothing (websocketpp)."""
    out = []
    for f in iter_cmake_files(root):
        rel = f.relative_to(root).as_posix()
        for i, ln in enumerate(_read_lines(f), 1):
            if "find_package" not in ln.lower():
                continue
            for m in _QUOTED_COMPONENTS.finditer(ln):
                out.append(Fix("find-package-quoted-components", "source",
                               "pass the components as a list, not one quoted string",
                               "a package config file sees one component named 'a;b' and "
                               "stops with 'Macro invoked with incorrect arguments'",
                               path=rel, line=i, old=m.group(0),
                               new=m.group("k") + m.group("v")))
    return out


_LIBCXX_ORDER = re.compile(r"tried including <[\w.]+> but didn't find libc\+\+'s")
SDP_INCLUDE_IMPLICIT = "\n".join(
    f"list(APPEND CMAKE_{lang}_IMPLICIT_INCLUDE_DIRECTORIES $ENV{{QNX_TARGET}}/usr/include)"
    for lang in ("C", "CXX"))
_PROBE_CALL = re.compile(r"\b(?:exec_program|execute_process)\s*\(", re.I)
_DUMPVERSION = re.compile(r"(?<![\w-])-dump(?:full)?version\b")
_COMPILER_VAR = re.compile(r"\$\{CMAKE_(?:C|CXX)_COMPILER\}")


def dumpversion_fixes(root: Path) -> list[Fix]:
    """qcc does not answer -dumpversion either ('cc: no files to process'), so a project
    that reads the gcc version this way gets an empty string and stops (SPTAG: 'GCC version
    must be at least 5.0!'). The gcc driver prints 12.2.0: run the probe with it."""
    out = []
    for f in iter_cmake_files(root):
        lines = _read_lines(f)
        text = "".join(lines)
        if not _DUMPVERSION.search(text):
            continue
        rel = f.relative_to(root).as_posix()
        starts = [text.count("\n", 0, m.start()) for m in _PROBE_CALL.finditer(text)]
        for start in starts:
            depth, end = 0, start
            for end in range(start, len(lines)):  # to the call's closing parenthesis
                depth += lines[end].count("(") - lines[end].count(")")
                if depth <= 0:
                    break
            call = lines[start:end + 1]
            if not _DUMPVERSION.search("".join(call)):
                continue
            for i, ln in enumerate(call, start + 1):
                if m := _COMPILER_VAR.search(ln):
                    out.append(Fix("qcc-dumpversion", "source", "ask the gcc driver for the "
                                   "compiler version", "qcc does not support -dumpversion",
                                   path=rel, line=i, old=m.group(0), new=QNX_GCC))
                    break
    return out


_IF_LINE = re.compile(r"^\s*(?:else)?if\s*\(", re.I)
_ID_IS_GNU = re.compile(r'(?P<var>"?\$\{CMAKE_(?:C|CXX)_COMPILER_ID\}"?|'
                        r'\bCMAKE_(?:C|CXX)_COMPILER_ID)\s+STREQUAL\s+"?GNU"?(?![\w|])')
_IS_GNU = re.compile(r"\bCMAKE_COMPILER_IS_GNU(?P<lang>CC|CXX)\b")
_UNKNOWN_COMPILER = re.compile(r"#error .*(?:unknown|unsupported|unrecognized) compiler", re.I)
_REJECTS_COMPILER = re.compile(r"\bQCC\b|compiler", re.I)


def compiler_id_fixes(root: Path, file: str) -> list[Fix]:
    """The project stops at configure because it knows GNU, Clang and MSVC but not QCC, the
    id CMake gives qcc (Dobby: 'Compiler QCC not configured'; SPTAG: 'Unrecognized compiler
    (use GCC or MSVC)'). qcc is gcc underneath: accept QCC wherever that file accepts GNU."""
    rel = rel_in_root(root, file)
    if rel is None or not rel.endswith((".txt", ".cmake")):
        return []
    out = []
    for i, ln in enumerate(_read_lines(root / rel), 1):
        if not _IF_LINE.match(ln) or "QCC" in ln:
            continue
        if m := _ID_IS_GNU.search(ln):
            old, new = m.group(0), f'{m.group("var")} MATCHES "^(GNU|QCC)$"'
        elif m := _IS_GNU.search(ln):
            lang = "C" if m.group("lang") == "CC" else "CXX"
            old, new = m.group(0), f'({m.group(0)} OR CMAKE_{lang}_COMPILER_ID STREQUAL "QCC")'
        else:
            continue
        out.append(Fix("qcc-compiler-id", "source", "accept QCC where the project accepts GNU",
                       "CMake identifies qcc as QCC, not GNU; qcc is gcc underneath",
                       path=rel, line=i, old=old, new=new))
    return out


_ADD_EXE = re.compile(r"add_executable\s*\(\s*\"?(?P<t>[\w.+-]+)", re.I)
_BUILD_RUN_OPTION = re.compile(r"option\s*\(\s*(?P<opt>\w*(?:POST_BUILD\w*TEST|TESTS?_(?:ON|AT|"
                               r"AFTER)_BUILD|RUN_TESTS?_ON_BUILD)\w*)", re.I)
# host tools a build may call, and the Ubuntu package that provides each
HOST_TOOL_PACKAGES = {"protoc": "protobuf-compiler", "flex": "flex", "bison": "bison",
                      "gperf": "gperf", "xxd": "xxd", "doxygen": "doxygen", "ragel": "ragel",
                      "swig": "swig", "nasm": "nasm", "yasm": "yasm", "perl": "perl"}


def _project_executables(root: Path) -> set[str]:
    names: set[str] = set()
    for f in iter_cmake_files(root):
        names.update(m.group("t") for m in _ADD_EXE.finditer(
            f.read_text(encoding="utf-8", errors="replace")))
    return names


def build_runs_tests_options(root: Path) -> list[str]:
    """CMake options that run the test programs as part of the build (jsoncpp's
    JSONCPP_WITH_POST_BUILD_UNITTEST)."""
    opts: list[str] = []
    for f in iter_cmake_files(root):
        for m in _BUILD_RUN_OPTION.finditer(f.read_text(encoding="utf-8", errors="replace")):
            if m.group("opt") not in opts:
                opts.append(m.group("opt"))
    return opts


_EXAMPLE_OPTION = re.compile(r"option\s*\(\s*(?P<opt>\w*EXAMPLES?)\b", re.I)


def example_options(root: Path) -> list[str]:
    """CMake options that build example programs (ZYDIS_BUILD_EXAMPLES)."""
    opts: list[str] = []
    for f in iter_cmake_files(root):
        for m in _EXAMPLE_OPTION.finditer(f.read_text(encoding="utf-8", errors="replace")):
            if m.group("opt") not in opts:
                opts.append(m.group("opt"))
    return opts


def command_not_found(root: Path, d: Diagnostic, kb: KnowledgeBase) -> list[Fix] | Unfixed:
    """A build step ran a program the host does not have (make: Error 127)."""
    cmd = d.symbol
    if cmd in _project_executables(root):
        opts = build_runs_tests_options(root) if "test" in cmd.lower() else []
        if opts:
            rid = "build-runs-target-program"
            return [Fix(rid, "port", f"do not run the tests during the build ({o}=OFF)",
                        f"the build runs {cmd}, a QNX program, on the build host",
                        Setting(f"-D{o}=OFF", "test programs only run on the QNX target",
                                rid, _src(kb, rid)), field="cmake_args") for o in opts]
        return Unfixed(d, "build-runs-target-program",
                       f"the build runs {cmd}, a program it builds for QNX, on the build host: "
                       "a cross build needs a host copy of it (build the project natively "
                       "first and point the build at that program)")
    pkg = HOST_TOOL_PACKAGES.get(cmd)
    return Unfixed(d, "host-tool-missing",
                   f"the build needs the host tool {cmd}"
                   + (f": sudo apt install {pkg}" if pkg else ""))


def _alloca_dup_fix(root: Path, rel: str, sym: str) -> Fix | None:
    return _after_includes(root, rel, ALLOCA_DUP_SHIM, "gnu-alloca-dup",
                           f"define {sym} for QNX (stack copy, as in glibc)",
                           f"QNX libc has no {sym}; strdup() instead would leak", sym)


def from_diagnostics(diags: Iterable[Diagnostic], kb: KnowledgeBase, sdp: SdpIndex | None,
                     root: Path, implicit: dict[str, Diagnostic] | None = None,
                     include_dir: Path | None = None,
                     ) -> tuple[list[Fix], list[Unfixed]]:
    """`implicit`: implicit-declaration warnings by function name (the call sites of
    functions that then fail to link), accumulated over build attempts.
    `include_dir`: the SDP's usr/include, to find where QNX declares a missing name."""
    fixes: dict[tuple[str, ...], Fix] = {}
    unfixed: list[Unfixed] = []
    h2r = kb.header_to_rule()
    i2r = kb.name_to_rule()
    implicit = implicit or {}
    shims = set(kb.rule("gnu-alloca-dup").functions) if "gnu-alloca-dup" in kb.rules else set()

    def add(f: Fix) -> None:
        fixes.setdefault(f.key(), f)

    for d in diags:
        if not d.is_error:
            continue
        if d.kind == "missing-header":
            rule = h2r.get(d.symbol)
            new = rule.header_map.get(d.symbol) if rule else None
            rel = rel_in_root(root, d.file)
            if rule and new and rel:
                fx = _include_fix(root, rel, d.line, d.symbol, new, rule.id)
                if fx:
                    add(fx)
                    continue
            hint = (f"{rule.title}: {rule.strategy}" if rule
                    else f"<{d.symbol}> is not in the QNX SDP")
            unfixed.append(Unfixed(d, rule.id if rule else "header-absent", hint))
        elif (d.kind == "undefined-reference" and d.symbol in shims and d.symbol in implicit
              and (rel := rel_in_root(root, implicit[d.symbol].file))
              and (afx := _alloca_dup_fix(root, rel, d.symbol))):
            add(afx)
        elif (d.kind == "undefined-reference" and d.symbol in implicit
              and not (sdp and sdp.has_symbol(d.symbol))
              and (hfxs := _header_or_source(root, d.symbol, include_dir, kb))):
            for f in hfxs:  # e.g. be32toh: a macro in <net/netbyte.h>, never included
                add(f)
        elif d.kind == "undefined-reference":
            sym = d.symbol
            flag =sdp.link_flag_for(sym) if sdp and re.fullmatch(r"\w+", sym) else None
            if flag:
                rid = _link_rule_for(kb, flag)
                lib = sdp.libs_for(sym)[0] if sdp else flag
                add(Fix(rid, "port", f"link {flag}", f"{sym} is in {lib} on QNX",
                        Setting(flag, f"{sym} and friends are in {lib} on QNX, not in libc",
                                rid, _src(kb, rid)), field="ldflags"))
            else:
                where = "not in the QNX SDP" if sdp else "unknown (no SDP index)"
                unfixed.append(Unfixed(d, i2r[sym].id if sym in i2r else "",
                                       f"{sym} is {where}: a project symbol or a missing "
                                       "feature"))
        elif (d.kind == "undeclared" and "optional-flag" in kb.rules
              and d.symbol in kb.rule("optional-flag").identifiers
              and (rel := rel_in_root(root, d.file))
              and (ofx := _optional_flag_fix(root, rel, d.symbol))):
            add(ofx)
        elif (d.kind in ("undeclared", "unknown-type")
              and (rel := rel_in_root(root, d.file))
              and (hfx := _qnx_header_fix(root, rel, d.symbol.removeprefix("::"),
                                          include_dir))):
            add(hfx)
        elif (d.kind in ("undeclared", "unknown-type")
              and (qfx := _qnx_source_fix(d.symbol.removeprefix("::"), include_dir, kb))):
            add(qfx)  # the header is included, but a strict -std= mode hides it
        elif d.kind == "driver-option" and (dofx := driver_option_fixes(root, d.symbol)):
            for f in dofx:
                add(f)
        elif d.kind == "char-narrowing":
            rid = "unsigned-char"
            add(Fix(rid, "port", "allow negative constants in char (aarch64)",
                    f"cc: narrowing conversion of '{d.symbol}' to 'char'; plain char is "
                    "unsigned on aarch64",
                    Setting("-Wno-narrowing", "char is unsigned on aarch64; the code puts "
                            "negative constants in char arrays (same bytes)", rid,
                            _src(kb, rid)), field="cflags"))
        elif d.kind == "link-error" and "recompile with -fPIC" in d.message:
            rid = "qcc-not-gnucc"
            add(Fix(rid, "port", "build position-independent code",
                    "ld: 'recompile with -fPIC'; the project adds -fPIC only for GCC, and CMake "
                    "identifies qcc as QCC",
                    Setting("-DCMAKE_POSITION_INDEPENDENT_CODE=ON",
                            "objects linked into a shared library must be PIC", rid,
                            _src(kb, rid)), field="cmake_args"))
        elif d.kind == "cmake-error" and (fw := _HOST_DISCOVERY.search(d.file)):
            rid = "test-discovery-on-host"
            var = f"CMAKE_{'CATCH' if fw.group(1) == 'Catch' else 'GTEST'}" \
                  "_DISCOVER_TESTS_DISCOVERY_MODE"
            add(Fix(rid, "port", "discover tests on the target, not on the build host",
                    f"{fw.group(0)} ran the cross-compiled test program on the host",
                    Setting(f"-D{var}=PRE_TEST", "test programs only run on the QNX target",
                            rid, _src(kb, rid)), field="cmake_args"))
        elif d.kind == "cmake-error" and (dms := _dumpmachine_fixes(root)
                                          or dumpversion_fixes(root)):
            for f in dms:
                add(f)
        elif (d.kind == "cmake-error" and _REJECTS_COMPILER.search(d.message)
              and (cid := compiler_id_fixes(root, d.file))):
            for f in cid:
                add(f)
        elif ((d.kind == "missing-package" and re.fullmatch(r"OpenMP(?:_C|_CXX)?", d.symbol))
              or (d.kind == "cmake-error" and "openmp" in d.message.lower())):
            # FindOpenMP's own message, or the project's (SPTAG: 'Could no find openmp!')
            rid = "qcc-openmp"
            add(Fix(rid, "port", "tell FindOpenMP how qcc does OpenMP",
                    "qcc compiles -fopenmp but does not link libgomp, so FindOpenMP's probe "
                    "fails; the SDP ships libgomp",
                    Setting(OPENMP_ARGS, "qcc: -fopenmp to compile, libgomp from the SDP to "
                            "link (FindOpenMP's probe does not know qcc)", rid,
                            _src(kb, rid)), field="cmake_args"))
        elif (d.kind == "cmake-error" and d.file.endswith("cmake_install.cmake")
              and _INSTALL_TO_HOST.search(d.message)
              and (ifx := install_prefix_fixes(root))):
            for f in ifx:
                add(f)
        elif (d.kind == "cmake-error" and d.file.endswith("Config.cmake")
              and _MACRO_ARGS.search(d.message)
              and (cfx := quoted_components_fixes(root))):
            for f in cfx:
                add(f)
        elif (d.kind == "compile-error" and (hm := _HIDDEN_FUNCTION.search(d.message))
              and (sfx := _qnx_source_fix(hm.group("s"), include_dir, kb, function=True))):
            add(sfx)
        elif (d.kind == "compile-error" and _UNKNOWN_COMPILER.search(d.message)
              and (cid := [x for c in iter_cmake_files(root)
                           for x in compiler_id_fixes(root, str(c))])):
            for f in cid:  # the project's CMake files set a "GNU" macro that stayed off (wabt)
                add(f)
        elif d.kind == "compile-error" and _LIBCXX_ORDER.search(d.message):
            rid = "sdp-include-is-implicit"
            add(Fix(rid, "port", "tell CMake the SDP headers are a default include folder",
                    "the project adds $QNX_TARGET/usr/include as a SYSTEM include folder; as "
                    "-isystem it comes before libc++'s headers, which then find the C ones",
                    Setting(SDP_INCLUDE_IMPLICIT, "CMake does not know qcc searches "
                            "$QNX_TARGET/usr/include by default, so it passes it as -isystem "
                            "ahead of libc++'s headers", rid, _src(kb, rid)), field="toolchain"))
        elif d.kind == "command-not-found":
            res = command_not_found(root, d, kb)
            if isinstance(res, Unfixed):
                unfixed.append(res)
            else:
                for f in res:
                    add(f)
        elif (d.kind == "missing-library" and d.symbol in OPTIONAL_ABSENT
              and (opt := _libc_only_fixes(root, d.symbol, "link-optional-absent",
                                           OPTIONAL_ABSENT[d.symbol]))):
            for fx in opt:
                add(fx)
        elif d.kind == "missing-library" and d.symbol in LIBC_ONLY:
            found = _libc_only_fixes(root, d.symbol)
            for fx in found:
                add(fx)
            if not found:
                unfixed.append(Unfixed(d, "link-libc-only", kb.rule("link-libc-only").strategy))
        else:
            rule = i2r.get(d.symbol.split("::")[-1]) if d.symbol else None
            unfixed.append(Unfixed(d, rule.id if rule else "",
                                   f"{rule.title}: {rule.strategy}" if rule else d.message))
    return list(fixes.values()), unfixed


# ---- applying ------------------------------------------------------------------------------
def _driver_option_edit(opt: str) -> tuple[str, str] | None:
    """(old, new) in a build file for a gcc option qcc rejects (F-017), or None."""
    if opt == "-pipe":  # a speed hint for the driver; qcc hands it to cc1, which rejects it
        return " -pipe", ""
    if opt.startswith("--param="):  # qcc knows only the two-word form
        return opt, "--param " + opt.removeprefix("--param=")
    if opt in ("-march=native", "-mtune=native", "-mcpu=native"):  # cross: no "native" CPU
        return opt, ""
    return None


_COMPILE_FLAGS = re.compile(r"\bset\s*\(\s*CMAKE_(?:C|CXX)_FLAGS|\badd_compile_options\s*\(", re.I)
_LIB_OPTION = r"-l(?!ang-)[A-Za-z_][\w.+-]*"
_LIB_OPTIONS = re.compile(rf"(?<![^\s\"]){_LIB_OPTION}(?: +{_LIB_OPTION})* ?")


def lib_in_compile_flags_fixes(root: Path) -> list[Fix]:
    """`-lm` in the compile flags: gcc ignores it with -c, but qcc counts it as a second
    input file and stops (SPTAG). Drop it there; the link rules add what the link needs."""
    out = []
    for f in iter_cmake_files(root):
        rel = f.relative_to(root).as_posix()
        for i, ln in enumerate(_read_lines(f), 1):
            if not _COMPILE_FLAGS.search(ln):
                continue
            for m in _LIB_OPTIONS.finditer(ln):
                out.append(Fix("qcc-driver-option", "source",
                               f"drop {m.group(0).strip()} from the compile flags",
                               "qcc counts -l as an input file, and rejects -c with -o and "
                               "several files", path=rel, line=i, old=m.group(0), new=""))
    return out


def driver_option_fixes(root: Path, opt: str) -> list[Fix]:
    """Rewrite a gcc driver option qcc rejects where the project's CMake files add it."""
    if opt == "-l":
        return lib_in_compile_flags_fixes(root)
    edit = _driver_option_edit(opt)
    if edit is None:
        return []
    old, new = edit
    out: list[Fix] = []
    files = [*root.rglob("CMakeLists.txt"), *root.rglob("*.cmake")]
    for p in sorted(files):
        rel = p.relative_to(root).as_posix()
        if any(part in ("build", ".git") or part.startswith("nto-") for part in p.parts):
            continue
        for n, ln in enumerate(_read_lines(p), 1):
            if old in ln and not ln.lstrip().startswith("#"):
                out.append(Fix("qcc-driver-option", "source",
                               f"qcc rejects {opt}: " + (f"use '{new}'" if new else "drop it"),
                               "qcc passes -pipe on to cc1, which rejects it, knows only "
                               "'--param NAME=V', not '--param=NAME=V', and a cross compiler "
                               "has no 'native' CPU", path=rel, line=n,
                               old=old, new=new))
    return out


def apply_source(root: Path, fix: Fix) -> bool:
    """Apply a one-line source edit. False if the line no longer matches."""
    p = root / fix.path
    lines = _read_lines(p)
    if not 0 < fix.line <= len(lines) or fix.old not in lines[fix.line - 1]:
        return False
    if fix.rule_id == "link-libc-only":  # replace the bare token only, never inside a word
        lib = fix.old.removeprefix("-l")
        new_line, n = _lib_token(lib).subn(fix.new, lines[fix.line - 1], count=1)
        if n == 0:
            return False  # only wrapped occurrences left: already applied
        lines[fix.line - 1] = new_line
    else:
        lines[fix.line - 1] = lines[fix.line - 1].replace(fix.old, fix.new, 1)
    with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write("".join(lines))
    return True


def apply_port(spec: PortSpec, fix: Fix) -> bool:
    if fix.setting is None:
        return False
    if fix.field == "ldflags":
        return spec.add_ldflag(fix.setting)
    if fix.field == "cmake_args":
        return spec.add_cmake_arg(fix.setting)
    if fix.field == "cflags":
        return spec.add_cflag(fix.setting)
    if fix.field == "toolchain":
        return spec.add_toolchain(fix.setting)
    return False


def apply(fix: Fix, spec: PortSpec, root: Path) -> bool:
    return apply_port(spec, fix) if fix.kind == "port" else apply_source(root, fix)
