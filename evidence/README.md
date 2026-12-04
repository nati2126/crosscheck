# Evidence: real runs on QNX 8.0

Outputs of `crosscheck port <github url>` runs, unedited apart from replacing the host home
directory with `~`. `collect.sh` copied them; rerun it to refresh.

- `results.md`: the summary table (`crosscheck results`).
- `qnx-target.txt`: `uname -a` and `pidin info` from the QEMU target (QNX 8.0.0, x86_64).
- `<library>/port/`: the generated port in the qnx-ports/build-files layout (`common.mk`,
  `nto-x86_64-o/Makefile`, `qnx.nto.toolchain.cmake`, `patches/qnx.patch`, `qnxtests.sh`).
- `<library>/report.html`: the run report: dependency matrix, every change and why, build
  attempts, QNX test results.
- `<library>/qnx/qnxtests.out`: one `QNXTEST <test> PASS|FAIL rc=.. secs=..` line per
  test, as printed on the QNX target. `qnx/logs/` has each test's output (open62541: only
  the failing tests, since the suite is large).

No QNX SDP files and no binaries: `collect.sh` refuses to copy a binary file.

Known failures, and why:

- open62541 (18 of 146 programs, all logs in `open62541/qnx/logs/`; 2 more tests are
  skipped), not yet fixed:
  - PubSub over UDP multicast (most of the 18): `Invalid connection parameters to
    "224.0.0.22"`. open62541 chooses the multicast interface only in `__linux__` and
    `__APPLE__` branches. `check_pubsub_udp_unicast`: the received value differs from the
    published one.
  - `check_musl_inet_pton`: errno is 3 (`ESRCH`), not `EAFNOSUPPORT`. The function sets
    `EAFNOSUPPORT`, but the test reads errno after another passing `ck_assert`, which calls
    into libcheck; probably that call changes errno on QNX (not verified).
  - `check_json_config` reads a file from the source tree, which is not on the target;
    `check_client_subscriptions` sees a connection closed with error 261.
- paho.mqtt.c (103/103): the client runs on QNX; paho's own test broker (paho.mqtt.testing)
  and test proxy (`test/mqttsas.py`) run on the host, as in paho's CI
  (`crosscheck test --localhost 192.168.122.1`). Earlier runs:
  - 95/103: the 8 `serverURIs` tests first try the host name `rubbish`, and the VM network's
    DNS forwarded plain names to the WSL/Windows resolver, which took 30 s to say "not
    found", as long as the tests wait. Fixed in the test network (libvirt
    `<dns forwardPlainNames='no'/>`), not in paho.
  - 51/103 against mosquitto on the QNX target: no WebSocket listener, no proxy, and no
    MQTT 5 behaviour of paho's broker (server topic aliases, UNSUBACK properties).
- zlib-ng (2 programs pass, 67 skipped): its other tests are CMake scripts run by `cmake`,
  which the target does not have. `zlib-ng/port/qnxtests.sh` lists each one. So 2/2 is not a
  result for zlib-ng's whole suite.

Limits of the target test runner (`qnxtests.py`):

- It judges a test by its exit code. CTest's `PASS_REGULAR_EXPRESSION` and
  `FAIL_REGULAR_EXPRESSION`, `SKIP_RETURN_CODE`, `ENVIRONMENT` and `WORKING_DIRECTORY` are
  not used.
- Tests run by a program outside the build (cmake, python) or named by a relative path are
  skipped, and counted as skipped.

`silent-failures/`: builds that succeed and are wrong on QNX. `scale/`: the 50-library runs.
