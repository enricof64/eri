#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Generate a VAPID key pair for Web Push (SPEC §434).

    python3 brain-assist/scripts/webpush_vapid.py --out /path/to/secrets/webpush

writes `vapid_private.key` (mode 0600) and `vapid_public.key` there and prints
the environment lines to set on brain-assist. Without `--out` the private key
is NOT printed (a terminal log is not a safe place): only the public key and a
reminder. Never commit the output; keep it with the other secrets and point
`WEBPUSH_VAPID_PRIVATE_KEY_FILE` at it. Changing the pair later invalidates
every browser subscription: people turn notifications on again.
"""
import argparse
import base64
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="directory for vapid_private.key / vapid_public.key (created 0700)")
    ap.add_argument("--force", action="store_true", help="overwrite existing key files")
    a = ap.parse_args()
    key = ec.generate_private_key(ec.SECP256R1())
    private = b64u(key.private_numbers().private_value.to_bytes(32, "big"))
    public = b64u(key.public_key().public_bytes(serialization.Encoding.X962,
                                                serialization.PublicFormat.UncompressedPoint))
    if not a.out:
        print("No --out given: the private key is not printed. Re-run with --out <dir>.", file=sys.stderr)
        print(f"WEBPUSH_VAPID_PUBLIC_KEY={public}   # of a key you did not save: do not use")
        return 2
    os.makedirs(a.out, mode=0o700, exist_ok=True)
    for name, value in (("vapid_private.key", private), ("vapid_public.key", public)):
        path = os.path.join(a.out, name)
        if os.path.exists(path) and not a.force:
            print(f"{path} exists: use --force to replace it (this logs everyone's browsers out of push)",
                  file=sys.stderr)
            return 1
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value + "\n")
    print("Set on brain-assist (secrets stay outside the repository):")
    print("  WEBPUSH_ENABLED=1")
    print(f"  WEBPUSH_VAPID_PRIVATE_KEY_FILE={os.path.join(a.out, 'vapid_private.key')}   # mount it read-only in the container")
    print(f"  WEBPUSH_VAPID_PUBLIC_KEY={public}")
    print("  WEBPUSH_SUBJECT=mailto:you@your-domain   # or https://your-domain; push services may contact it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
