# 50 libraries, rules only

The 50 most-starred CMake C/C++ libraries in a 2,000-repo candidate list that were not in
qnx-ports/build-files, minus projects that cannot target QNX by their own description (Windows-only,
bindings, GPU, desktop UI). `crosscheck port`, no AI, no human help, 45 minutes each.
By package name, at least 5 of the 50 are packaged on repo.oss.qnx.com: fmt, jsoncpp and
cxxopts (built here), doctest and cereal (not built).

| Run | Built | What it measures |
|---|---|---|
| 1 | 8/50 | rules written before this list was run |
| 2 | 13/50 | rules added after reading run 1's failures |
| 3 | 14/50 | rules added after reading run 2's failures |

- **Runs 2 and 3 are development numbers:** their rules come from the same libraries. Run 1
  is the only unseen result, and `fmt`, one of its 8, had already been ported by hand, so
  the unseen figure is **7/49**.
- **"Built" means `make install` finished.** No tests ran on QNX in these batches. Five of
  the 14 have tests for the target; 4 are header-only (cpp-httplib, GSL, cxxopts, range-v3)
  and cmatrix is a program.
- Run 2 was interrupted by a network outage; the 13 libraries it hit were rerun with the
  same code. Dependency ports were cached between runs.

Run 3's 36 failures, by first error:

| Cause | Libraries |
|---|---|
| A package QNX does not have, or whose port does not build | 11 |
| A tool the build host does not have (Ragel, protoc, gperf, python, a program the project builds) | 5 |
| The project does not recognise qcc or QNX | 4 |
| Linux-only headers (epoll, execinfo, syscall) | 3 |
| Other (one timeout, CMake too old, compile errors, project scripts) | 13 |

Three of the 36 were retried after rules were added: wabt and websocketpp (header-only, without
its tests, which do not build) now build; SPTAG does not (it overwrites `CMAKE_CXX_FLAGS`, so
the port's define is lost). They are not in the table.

Per library: `run1-rules-only.json`, `run2-rules.json`, `run3-rules.json`. Two recorded
first errors are misleading: SPTAG's is a harmless linker note, and thrift's is empty because
it hit the time limit.
