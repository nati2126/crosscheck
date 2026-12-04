# It compiled. It was still wrong.

Each row: with the other fixes, the library's QNX 8.0 build finishes, and its own tests, or
its configure results, show that it is wrong. Crosscheck has a rule for each.

| Library | Without the rule | With the rule | QNX fact | Rule |
|---|---|---|---|---|
| sockpp 1.0.0 | builds, 30/33 test cases pass | 33/33 | `sockaddr_in` has a `sin_len` byte; the code sets it only for Apple and BSD ([F-014](../../docs/ground-truth.md#f-014)) | `bsd-sockaddr-len` |
| yaml-cpp 0.9.0 | builds, 1007/1008 test cases pass | 1008/1008 | `0.123456789` reads back as `0.12345678900000001`; linking the official muslflt port fixes it (the failing conversion was not isolated) | `float-format` |
| open62541 1.5.10 | builds, 127/146 test programs pass | 128/146 | QNX `strtod` is one bit off at the edge of the double range ([F-015](../../docs/ground-truth.md#f-015)), in `check_types_builtin_json` | `float-format` |
| nng | builds, 5 features silently off (no test fails at configure) | all 5 on | four checks need `libsocket`, and `AF_INET6` is in another header ([F-004](../../docs/ground-truth.md#f-004)) | `cmake-check-needs-libsocket`, `cmake-check-header-layout` |

- The other rules (dependencies, `-lsocket`, test discovery) were applied on both sides.
- nng was ported by hand, with its other fixes (F-003). Its row compares CMake's results, not test results.
- open62541 still has 18 failing programs, listed in [`../README.md`](../README.md).

Files, from the runs:

- `sockpp-without-fix-build.txt`: the full build, 0 errors and no compiler warnings.
  `sockpp-without-fix-tests.txt`: the test output on QNX
  (`127.0.0.1:12345 == 127.0.0.1:12345` is reported as a failure, because the two addresses
  differ in `sin_len`). With the rule: [`../sockpp/`](../sockpp/).
- `yaml-cpp-without-fix-tests.txt`: the failing test. With the rule:
  [`../yaml-cpp/`](../yaml-cpp/).
- `open62541-without-fix-tests.txt`: the first test round, before the rule. With it:
  [`../open62541/`](../open62541/). One program's result differs between them.
- `nng-without-fix-cmake.txt`, `nng-with-fix-cmake.txt`: nng's `NNG_HAVE_*` results from
  the QNX configure.
