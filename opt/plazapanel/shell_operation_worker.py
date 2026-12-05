#!/usr/bin/env python3
"""Run existing PlazaPanel file operations under the SSH account."""

import os
import sys
from site_socket_shell import serve


class PipeConnection:
    def settimeout(self, seconds):
        pass

    def recv(self, count):
        return os.read(0, count)

    def sendall(self, data):
        view = memoryview(data)
        while view:
            written = os.write(1, view)
            if written <= 0:
                raise OSError("Worker output closed")
            view = view[written:]


if __name__ == "__main__":
    if len(sys.argv) != 2 or os.geteuid() == 0:
        sys.exit("Unprivileged worker required")

    try:
        serve(PipeConnection(), sys.argv[1])
    except Exception as exc:
        import json
        import traceback
        traceback.print_exc(file=sys.stderr)
        os.write(
            1,
            (
                json.dumps({
                    "ok": False,
                    "error": "File operation failed"
                }) + "\\n"
            ).encode()
        )
