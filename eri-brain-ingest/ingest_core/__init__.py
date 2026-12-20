# SPDX-License-Identifier: MPL-2.0
"""Building blocks of the ingest service (see ``ingest.py`` for the entry point)."""
import logging
import sys

# Shared libraries (brain_core) live outside the service directory; the
# Dockerfile copies them to /app/packages. This must run before any
# ``brain_core`` import in the submodules.
sys.path.insert(0, "/app/packages")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


class _RedactSecrets(logging.Filter):
    """httpx logs every request line at INFO with the full URL. Some upstream APIs take their key in the query
    string (Dawarich: `?api_key=`), so the key ended up in `docker logs`. The VALUE of any credential-like query
    parameter is replaced; the request line itself stays (it is how a 400 or a 401 gets diagnosed)."""

    _RE = None

    def filter(self, record):
        import re
        if _RedactSecrets._RE is None:
            _RedactSecrets._RE = re.compile(r"([?&](?:api[_-]?key|key|token|access_token|secret|password|pass|auth)=)"
                                            r"[^&\s\"']+", re.I)
        if isinstance(record.args, tuple):
            # strings and httpx.URL objects: anything whose text may carry a query string
            record.args = tuple(_RedactSecrets._RE.sub(r"\1***", str(a)) if isinstance(a, str) or
                                type(a).__name__ == "URL" else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = _RedactSecrets._RE.sub(r"\1***", record.msg)
        return True


for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).addFilter(_RedactSecrets())
