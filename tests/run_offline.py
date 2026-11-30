"""Run the whole test suite with outside networking refused and no Gemini key.

    uv run python -m tests.run_offline
"""

import os
import socket
import sys
import unittest


def main() -> int:
    for name in list(os.environ):
        if name.startswith(("GEMINI", "GOOGLE")):
            del os.environ[name]
    blocked: list = []

    def is_local(host) -> bool:
        return host in (None, "localhost", "::1") or str(host).startswith("127.")

    real_lookup = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        if not is_local(host):
            blocked.append(host)
            raise OSError("network blocked by tests.run_offline")
        return real_lookup(host, *args, **kwargs)

    def guard(real):
        def connect(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6) and not is_local(address[0]):
                blocked.append(address)
                raise OSError("network blocked by tests.run_offline")
            return real(self, address)
        return connect

    socket.getaddrinfo = lookup
    socket.socket.connect = guard(socket.socket.connect)
    socket.socket.connect_ex = guard(socket.socket.connect_ex)

    result = unittest.TextTestRunner(verbosity=1).run(
        unittest.defaultTestLoader.discover("."))
    failed = len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)
    print(f"run={result.testsRun} passed={result.testsRun - failed - len(result.skipped)} "
          f"failed={failed} skipped={len(result.skipped)} "
          f"outside_connections_attempted={len(blocked)}")
    return 0 if result.wasSuccessful() and not blocked else 1


if __name__ == "__main__":
    sys.exit(main())
