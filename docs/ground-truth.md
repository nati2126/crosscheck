# Ground truth: QNX 8.0 facts Crosscheck relies on

We ported two libraries to QNX 8.0 by hand (fmt: 602/602 tests pass, nng: 64/64) and wrote
down every problem. Each rule in Crosscheck's knowledge base that is not from the QNX docs
cites one of the sections below. Probes are in [`probes/`](../probes/).

Setup: QNX SDP 8.0, `qcc -Vgcc_ntox86_64` (gcc 12.2), QEMU x86_64 target, Nov 2026.

<a id="f-001"></a>
## F-001: regex is in libregex, not libc

- **Symptom:** `undefined reference to 'regcomp'` (also `regexec`, `regfree`).
- **Fact:** the POSIX regex functions are in `libregex.so.1`.
- **Fix:** link `-lregex`.
- **Crosscheck:** the SDP index maps every symbol to its library, so any missing `-l` is found
  the same way (`-lsocket`, `-lregex`, `-lm`, ...).

<a id="f-002"></a>
## F-002: QNX printf differs on `%a` and very long `long double` output

- **Symptom:** 3 fmt tests compare against the platform `snprintf` and fail. fmt itself is
  right.
- **Fact:** QNX libc picks another leading hex digit for `%a` (allowed by C11) and is not exact
  for `%.1000Lf`.
- **Fix:** link the `muslflt` port (as other qnx-ports do); then 602/602 pass.
- **Crosscheck:** warns when tests compare float output with the C library.

<a id="f-003"></a>
## F-003: there is no `<sys/errno.h>`

- **Symptom:** `fatal error: sys/errno.h: No such file or directory`.
- **Fix:** include `<errno.h>` (standard C, works everywhere).
- **Crosscheck:** rule `nonstandard-sys-headers`, auto-fix.

<a id="f-004"></a>
## F-004: CMake checks fail silently on QNX

No build error: features are just switched off. In nng this disabled IPv6, `socketpair`,
`sendmsg`/`recvmsg` and peer credentials.

- **Cause A:** `sendmsg`, `recvmsg`, `socketpair`, `getpeereid` are in `libsocket`. A check
  links only libc, so it fails. **Fix:** `-DCMAKE_REQUIRED_LIBRARIES=socket`.
- **Cause B:** `AF_INET6` is defined only in `<sys/socket.h>`, and `<netinet/in.h>` does not
  include it. `check_symbol_exists(AF_INET6 netinet/in.h ...)` fails. **Fix:** check
  `"sys/socket.h;netinet/in.h"`.
- **Crosscheck:** predicts every check result from the SDP. On nng it matches the real QNX
  `CMakeCache.txt` for 42 of 44 checks, 0 wrong (the other 2 are reported as unknown).

<a id="f-005"></a>
## F-005: pipes don't report POLLHUP when the writer closes

- **Symptom:** nng tests pass, then hang at exit.
- **Fact:** `poll()` on the read end returns `POLLIN` only. A socketpair returns `POLLIN|POLLHUP`.
  Probe: `pipe_pollhup.c`.
- **Fix:** don't use POLLHUP as a shutdown signal; use an explicit flag.
- **Crosscheck:** rule `pollhup-pipe` (warning).

<a id="f-006"></a>
## F-006: `getaddrinfo` returns `EAI_ADDRFAMILY`

- **Fact:** for a malformed numeric host QNX returns `EAI_ADDRFAMILY` (1); glibc returns
  `EAI_NONAME`. Probe: `nng_errnos.c`.
- **Fix:** handle `EAI_ADDRFAMILY` (inside `#ifdef`) next to `EAI_NONAME`.
- **Crosscheck:** rule `eai-addrfamily`.

<a id="f-007"></a>
## F-007: different errno for the same error

- **Fact:** UDP `sendmsg` to an `AF_UNIX` address fails with `ENOENT` (Linux: `EAFNOSUPPORT`).
  Probe: `nng_errnos.c`.
- **Fix:** check the address family before the call.

<a id="f-008"></a>
## F-008: connecting to a stale UNIX socket gives ENOENT

- **Fact:** `connect()` to a socket file with no listener fails with `ENOENT`, not
  `ECONNREFUSED`. Probe: `nng_errnos.c`.
- **Fix:** treat `ENOENT` like `ECONNREFUSED` when cleaning up stale sockets.
- **Crosscheck:** rule `unix-stale-socket`.
- **Note:** errno *numbers* differ from Linux too (`ECONNREFUSED` is 261).

<a id="f-009"></a>
## F-009: `/dev/urandom` reads are slow

- **Fact:** one 4-byte read costs about 25 µs (a message to the `random` resource manager).
  Reading 4 KiB at once is about 180× cheaper per byte. Probe: `urandom_cost.c`.
- **Effect:** nng's 5 MiB test message, filled byte by byte, takes 137 s on QEMU.
- **Crosscheck:** rule `urandom-cost` (info); test timeouts are scaled for QEMU.

<a id="f-010"></a>
## F-010: socketpair sockets have no peer credentials

- **Fact:** `getpeereid()` and `LOCAL_PEERCRED` fail with `ENOTCONN` on socketpair sockets.
  They work on `connect()`/`accept()` sockets. Probe: `peercred.c`.
- **Crosscheck:** rule `so-peercred`.

<a id="f-011"></a>
## F-011: no libpthread, librt or libdl

- **Fact:** `-lpthread`, `-lrt` and `-ldl` fail with `cannot find -l...`. The functions are in
  libc. `-pthread` works. Probe: `link_flags.sh`.
- **Fix:** drop those libraries on QNX; use `Threads::Threads` and `${CMAKE_DL_LIBS}`.
- **Crosscheck:** rules `link-libc-only` and `cmake-check-lib-in-libc`.

<a id="f-012"></a>
## F-012: Linux-only identifiers that stop the compile

Captured with qcc 12.2 (real output in `tests/data/diag/`).

- **`MSG_MORE`** is undeclared ("did you mean 'MSG_EOR'?"). It is a send-corking hint, so
  `#define MSG_MORE 0` under `#ifndef` keeps the behavior correct. The same applies to
  `O_NOATIME` and `MAP_POPULATE`. `MSG_NOSIGNAL` does exist on QNX.
- **`struct dirent` has no `d_type`**, and there is no `DT_DIR`. `fstatat()`, `dirfd()` and
  `AT_SYMLINK_NOFOLLOW` exist, so `fstatat(dirfd(d), e->d_name, &st, AT_SYMLINK_NOFOLLOW)` plus
  `S_ISDIR()` is a one-line replacement.
- **`strdupa` / `strndupa`** don't exist (only an implicit-declaration warning, then an
  undefined reference at link time). `<alloca.h>` exists. The shim works like glibc's
  macros (a gcc statement expression on `__builtin_alloca`), so the copy stays on the
  stack. `strdup()` instead would leak, which a 7B model proposed and the tests didn't catch.
- **`SO_PEERCRED`** is undeclared ("did you mean 'SO_PEERLABEL'?"). See F-010.
- **`<sys/syscall.h>`** does not exist. `gettid()` is declared in `<sys/process.h>`.
- **`cpu_set_t`** is unknown. Affinity uses QNX runmasks (`ThreadCtl(_NTO_TCTL_RUNMASK, ...)`),
  which is a redesign.
- **Crosscheck:** `optional-flag` and `gnu-alloca-dup` (auto-fix), and `dirent-d-type`
  (AI-assisted, with this strategy given to the model).

<a id="f-013"></a>
## F-013: strict `-std=` modes hide POSIX declarations

- **Symptom:** spdlog (`CMAKE_CXX_EXTENSIONS OFF`, so `-std=c++17`) fails with `'::fstat' has
  not been declared`, `'::getpid' has not been declared` and so on, although it includes
  `<sys/stat.h>` and `<unistd.h>`.
- **Fact:** QNX headers declare POSIX functions behind `__EXT_*` macros, and strict modes leave
  them off. glibc declares them anyway. Probe with q++ 12.2 (`stat` + `getpid` + `isatty`):
  `-std=gnu++17` OK, `-std=c++17` fails, `-std=c++17 -D_QNX_SOURCE` OK,
  `-std=c++17 -D_POSIX_C_SOURCE=200809L` OK.
- **Convention:** 82 of 132 official ports define `_QNX_SOURCE` in common.mk.
- **Crosscheck:** rule `strict-mode-hides-posix`. It adds `-D_QNX_SOURCE` when an undeclared name
  is one the SDP declares behind an `__EXT_*` gate.

<a id="f-014"></a>
## F-014: `sin_len` exists, but QNX is neither BSD nor Apple

- **Symptom:** sockpp builds, then 3 of 33 test cases fail on QNX with
  `REQUIRE( sock.address() == ADDR )` expanding to `127.0.0.1:12345 == 127.0.0.1:12345`.
- **Fact:** QNX's `sockaddr_in` has `sin_len` (also `sin6_len`, `sa_len`, `sun_len`), and
  `getsockname()` fills it. sockpp sets it only `#if defined(__APPLE__) || defined(BSD)`, so
  its own addresses keep 0 there and its `memcmp`-based `operator==` fails.
- **Crosscheck:** rule `bsd-sockaddr-len`. Before the first build it adds
  `|| defined(__QNX__)` to such guards.

<a id="f-015"></a>
## F-015: `strtod` rounds wrongly at the edges of the double range

- **Symptom:** open62541's `check_types_builtin_json` fails on QNX:
  `memcmp(&srcData, &outData, sizeof(UA_Double)) == 0` after a JSON round trip of the
  largest subnormal double, `(2^53-1) * 2^-1074`.
- **Fact:** measured with [`probes/strtod_subnormal.c`](../probes/strtod_subnormal.c) on QNX
  8.0 x86_64. QNX libc `strtod` returns `000ffffffffffffe` for `2.2250738585072009e-308`
  (want `000fffffffffffff`, one ULP off) and **+inf** for `1.7976931348623157e308`
  (`DBL_MAX`). `0.1`, `1 + 1 ULP`, the smallest subnormal and the smallest normal are exact.
  Linked with the official muslflt port, all 6 values are exact.
- **Crosscheck:** rule `float-format`. A test that fails comparing a double's bytes
  (`memcmp(..., sizeof(double))`) links muslflt and retests.

<a id="f-016"></a>
## F-016: `char` is unsigned on aarch64

- **Symptom:** yaml-cpp builds for x86_64; for aarch64 its tests fail to compile:
  `narrowing conversion of '-58' from 'int' to 'char' [-Wnarrowing]` (`test/binary_test.cpp`).
- **Fact:** `qcc -Vgcc_ntoaarch64le` defines `__CHAR_UNSIGNED__`; `qcc -Vgcc_ntox86_64` does
  not. In C++11 a negative constant in a braced `char` initializer is then an error, not a
  warning. This follows the Arm 64-bit ABI, where plain `char` is unsigned.
- **Crosscheck:** rule `unsigned-char`: add `-Wno-narrowing`. The stored byte is the same; only
  the diagnostic goes. build-files CI builds every `nto-*` folder, so this breaks a port PR
  that was only built for x86_64.

<a id="f-017"></a>
## F-017: `qcc` rejects some gcc driver options

- **Symptom:** sogou/workflow and krallin/tini fail on their first file:
  `cc1plus: error: command-line option '-pipe' is valid for the driver but not for C++`, and
  `cc: unknown option: '--param=ssp-buffer-size=4'`.
- **Fact:** measured with `qcc -Vgcc_ntox86_64` and `q++ -Vgcc_ntox86_64_cxx` (SDP 8.0): `-pipe`
  fails for C and C++ (qcc hands it to `cc1`/`cc1plus`); `--param=ssp-buffer-size=4` fails,
  `--param ssp-buffer-size=4` and `-Wc,--param=ssp-buffer-size=4` work.
- **Crosscheck:** rule `qcc-driver-option`. Where the project's CMake files add the option, drop
  `-pipe` (a speed hint) and rewrite `--param=X` as `--param X`, which gcc accepts too.

<a id="f-018"></a>
## F-018: no kqueue on QNX; `devs/sys/event.h` is for drivers

- **Symptom:** sogou/workflow's poller uses kqueue on every non-Linux system:
  `sys/event.h: No such file or directory`. Given "headers with that name:
  devs/sys/event.h", the local model swapped the include, and the port loop's check accepted
  it: the error was gone from the edited file and the new one was inside the SDP header.
- **Fact:** measured on SDP 8.0: `devs/sys/event.h` is io-sock's FreeBSD kernel header (it
  needs `sys/_types.h`, which applications do not have); `libc.so` exports no `kqueue` or
  `kevent`.
- **Crosscheck:** rule `kqueue` (manual: redesign, like epoll); SDP facts mark `devs/`
  headers as driver-kit only; an AI edit is rejected for a new error in any header
  the edited file includes, not only in the file.

<a id="f-019"></a>
## F-019: projects that reject the compiler id QCC

- **Symptom:** in the 50-library run, Dobby stops at configure with `Compiler QCC not
  configured` and SPTAG with `Unrecognized compiler (use GCC or MSVC)!`: an `if/elseif` chain
  on `CMAKE_CXX_COMPILER_ID` knows GNU, Clang and MSVC.
- **Fact:** CMake identifies `qcc`/`q++` as `QCC` (SDP 8.0: `CMAKE_CXX_COMPILER_ID=QCC`); the
  compiler underneath is gcc 12 and takes gcc's options.
- **Crosscheck:** rule `qcc-compiler-id`. In the CMake file that stopped, `... STREQUAL "GNU"`
  becomes `MATCHES "^(GNU|QCC)$"` and `CMAKE_COMPILER_IS_GNUCXX` becomes
  `(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID STREQUAL "QCC")`. The rebuild checks it.
  Not fixed: a check inside a dependency the build downloads (libigl's embree).

<a id="f-020"></a>
## F-020: build steps that run a program on the build host

- **Symptom:** jsoncpp and OpenCC stop with `make: *** [...] Error 127` and
  `/bin/sh: 1: ../../bin/jsoncpp_test: not found`; nanopb with
  `FileNotFoundError: ... 'protoc'`. Before this rule Crosscheck said "build failed without a
  parsable error".
- **Fact:** Error 127 is "command not found". jsoncpp runs its test program after linking
  (`JSONCPP_WITH_POST_BUILD_UNITTEST`, default ON); OpenCC runs its `opencc_dict` tool to
  build dictionaries. Both are QNX programs, which cannot run on the Linux host. nanopb's
  generator calls the host's `protoc`.
- **Crosscheck:** rule `build-runs-target-program`: a test program run during the build gets
  its option turned off; a tool the project builds and runs is reported (it needs a native
  build first). Rule `host-tool-missing` names the tool and its Ubuntu package.

<a id="f-021"></a>
## F-021: only the tests or examples fail to build

- **Symptom:** the library builds, but GSL's tests stop on `-Werror=unused-variable`
  (`span_tests.cpp`), leveldb's bundled gmock does not link, and zydis's example
  `ZydisPerfTest.c` has `#error "Unsupported platform detected"`.
- **Crosscheck:** when every remaining error is in test code (a test file or folder, or a
  test framework library), rule `tests-do-not-build` builds the library without its tests and
  the report says why. When every error is in `examples/`, rule `examples-off` sets the
  project's examples option to OFF.

<a id="f-022"></a>
## F-022: run 2 of the 50-library batch

- **`-dumpversion`.** SPTAG reads the gcc version with
  `exec_program(${CMAKE_CXX_COMPILER} ARGS -dumpversion ...)`.
  - qcc prints `cc: no files to process` and exits 1, so the version is empty and configure
    stops with `GCC version must be at least 5.0!`.
  - `ntox86_64-gcc -dumpversion` prints `12.2.0`.
  - Rule `qcc-dumpversion` runs the probe with the gcc driver, like `qcc-dumpmachine`.
- **OpenMP.** LightGBM stops with `Could NOT find OpenMP_C`, and SPTAG with its own
  `Could no find openmp!`.
  - The SDP ships `x86_64/lib/libgomp.so.1` and gcc's `omp.h`.
  - `qcc -fopenmp` compiles, but its link step does not add libgomp, so FindOpenMP's probe
    fails with `undefined reference to 'GOMP_parallel'`.
  - Rule `qcc-openmp` passes `OpenMP_<lang>_FLAGS=-fopenmp` and
    `OpenMP_gomp_LIBRARY=$(QNX_TARGET)/$(CPUVARDIR)/lib/libgomp.so.1`.
  - Checked with a CMake project: FindOpenMP reports version 4.5, and the program links
    `libgomp.so.1`.
  - On the QNX 8.0 VM it prints `threads=2 max=2` (2 CPUs), and `threads=3` with
    `OMP_NUM_THREADS=3`.
- **Boost.** muduo, websocketpp and hyperscan need Boost, and the official boost port builds.
  - The boost port also builds Boost.Python, against `$QNX_TARGET/usr/include/python3.11`
    if that exists, else against `python3.8`. This SDP 8.0 has `python3.13` only.
  - That one target fails (`pyconfig.h: No such file`) out of 2,758, so `make install`
    fails, and each library rebuilt Boost for about 43 minutes.
  - Crosscheck now passes `B2_EXTRA_OPTS=--without-python` when the SDP has neither of
    those versions.
  - It also remembers a dependency port that failed, so the next library does not build it
    again.
- **Source folders named `build`.** Crosscheck copied the source without any folder named
  `build` or `out`, to leave out build output.
  - thrift keeps its CMake modules in `build/cmake`, proxygen keeps them in
    `build/fbcode_builder`, and SPTAG's bundled zstd keeps them in `build/cmake`, so
    configure failed with `include could not find requested file`.
  - It now skips such a folder only if it holds build output (`CMakeCache.txt`,
    `CMakeFiles`, `build.ninja`).
- **`-march=native`.** muduo adds it, and qcc's cc1 stops with
  `bad value 'native' for '-march=' switch`: a cross compiler has no "native" CPU. Rule
  `qcc-driver-option` now drops `-march=native`, `-mtune=native` and `-mcpu=native`.
- **The SDP headers as `-isystem`.** thrift and wabt stop in libc++ with
  `#error <cstddef> tried including <stddef.h> but didn't find libc++'s <stddef.h> header`.
  - The project adds `$QNX_TARGET/usr/include` as a `SYSTEM` include folder (through a
    found package).
  - CMake does not know qcc searches that folder by default, so it passes
    `-Wp,-isystem,$QNX_TARGET/usr/include`, which comes before libc++'s `c++/v1` folder.
  - Reproduced with a 4-line project: 18 errors. With
    `list(APPEND CMAKE_CXX_IMPLICIT_INCLUDE_DIRECTORIES $ENV{QNX_TARGET}/usr/include)` in the
    toolchain file, CMake leaves the flag out and it builds.
  - Rule `sdp-include-is-implicit` adds that line, for C and C++, to the port's toolchain
    file.
- **Absolute install paths.** LightGBM builds, then `make install` stops with
  `cannot copy file ... to "/usr/local/bin/lightgbm": Permission denied`.
  - It installs with `DESTINATION ${CMAKE_INSTALL_PREFIX}/bin`. An absolute destination is
    not redirected by `CMAKE_STAGING_PREFIX`, so it points at the build host.
  - Rule `install-absolute-destination` makes it `DESTINATION bin`, which means the same
    under the prefix.
- **A quoted component list.** websocketpp calls
  `find_package(Boost 1.39.0 COMPONENTS "${WEBSOCKETPP_BOOST_LIBS}")`. The quotes make the
  list one component, `system;thread`.
  - CMake's old FindBoost module split it. `BoostConfig.cmake` from the boost port (1.82)
    looks up `Boost_FIND_REQUIRED_system`, finds nothing, and stops with
    `boost_find_component Macro invoked with incorrect arguments`. This is not QNX-specific:
    any Boost >= 1.70 does the same.
  - Rule `find-package-quoted-components` removes the quotes.
- **Crosscheck's own bug: a broken toolchain file.** In the trial after run 2, thrift and
  wabt stopped with `CMAKE_MAKE_PROGRAM is not set`. The comment for the two-line
  `sdp-include-is-implicit` setting contained the setting, so its second line ended in
  `: CMake does not know ...`, which is not valid CMake. The comment is now the reason
  only, and a test checks every toolchain line is a comment or a whole command.

<a id="f-023"></a>
## F-023: run 3 of the 50-library batch

- **`-l` in compile flags.** SPTAG has `-lm -lrt` in `CMAKE_CXX_FLAGS`. gcc ignores them
  with `-c`; qcc stops with
  `cc: Can't specify -P, -C, -E, -c or -S with -o and have multiple files`.
  - Reproduced: `qcc -Vgcc_ntox86_64 -lm -o a.o -c a.c` fails, and works without `-lm`.
  - Rule `qcc-driver-option` drops `-l...` from the compile flags.
- **A linker note is not an error.** Crosscheck reported SPTAG's failure as
  `ld: NOTE: This behaviour is deprecated`, which comes with an ordinary warning. `NOTE:`
  lines are now warnings.
- **`#error unknown compiler`.** wabt's CMake file sets `COMPILER_IS_GNU` from
  `CMAKE_C_COMPILER_ID STREQUAL "GNU"`. Nothing fails at configure, but its `config.h` then
  stops the compile. Rule `qcc-compiler-id` now also runs on this error.
- **Install paths made absolute.** websocketpp uses the CMake wiki's
  `set(${var} "${CMAKE_INSTALL_PREFIX}/${${var}}")`, and stops at install with
  `cannot create directory: /usr/local/lib/cmake/websocketpp`. Rule
  `install-absolute-destination` keeps the path relative, unless the project calls
  `file(RELATIVE_PATH)`, which needs absolute paths. (A first version used
  `CMAKE_STAGING_PREFIX`. It built, but put this machine's stage path in the installed
  `websocketpp-config.cmake`.)
- **`stat` hidden by `-std=c++17`.** SPTAG stops with
  `no matching function for call to 'stat::stat(const char*&, stat*)'`: the struct is
  declared and the function is not. Reproduced in 3 lines: fails with `-std=c++17`, builds
  with `-std=gnu++17` or `-D_QNX_SOURCE`. Rule `strict-mode-hides-posix` now covers it,
  but SPTAG overwrites `CMAKE_CXX_FLAGS`, so the define is lost and it still fails.
- **Not Crosscheck:** `ports/libzmq` in build-files has a README and no build folder
  (BehaviorTree.CPP), and libigl's compiler check is in embree, which configure downloads.

<a id="sdp-inventory"></a>
## SDP inventory (from `crosscheck sdp-index`)

Crosscheck reads these facts from **your** SDP; it does not ship them.

- Present: `sys/inotify.h` (link `-lfsnotify`), `sys/auxv.h`, `poll`, `select`.
- Absent: `sys/epoll.h`, `sys/eventfd.h`, `sys/timerfd.h`, `sys/signalfd.h`, `endian.h`,
  `sys/endian.h`, `execinfo.h`, `getrandom`, `prctl`.
- `getentropy` and `arc4random` exist only inside `libunbound`, and `strchrnul` only inside
  `libasan`, so they don't count as available.
- `libatomic.a` is in `$QNX_TARGET/x86_64/lib/gcc/12.2.0/`.
