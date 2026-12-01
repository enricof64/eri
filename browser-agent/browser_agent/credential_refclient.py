# SPDX-License-Identifier: AGPL-3.0-only
"""REFERENCE client of the credential hand-off: plays the person's phone (SPEC §232).

Not a product client. It exists so the whole chain runs in CI and so the real clients
(Android, iOS, desktop, web) have an executable definition of the message formats to
match. It uses the same library as the agent: it proves the protocol is consistent, NOT
that another HPKE implementation (Tink, BouncyCastle, CryptoKit) interoperates (not
verified, SPEC §232).

What a real device must also do and this does not: ask the biometric through a hardware
key that can sign only after it (here the P-256 key is a plain software key).
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives.asymmetric import ec

from . import credcrypto as cc
from .credcrypto import CredError


class Phone:
    def __init__(self, label: str = "reference-phone"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.label = label
        self.agent_pub: Optional[bytes] = None
        self.agent_kid = ""
        self.kid = cc.kid_of(cc.public_der(self.key.public_key()))

    def pair(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """The scan: pin the agent's identity key, answer with our public key, MAC'd under the PSK."""
        if payload.get("v") != 1 or payload.get("typ") != "eri.credential.pair":
            raise CredError("payload")
        self.agent_pub = cc.b64d(payload["agent_pub"])
        self.agent_kid = payload["agent_kid"]
        if cc.kid_of(self.agent_pub) != self.agent_kid:
            raise CredError("payload")
        der = cc.public_der(self.key.public_key())
        mac = cc.pair_reply_mac(cc.b64d(payload["psk"]), self.agent_kid, der, self.label)
        return {"v": 1, "typ": "eri.credential.pair.reply", "agent_kid": self.agent_kid,
                "phone_pub": cc.b64e(der), "label": self.label, "mac": cc.b64e(mac)}

    def inspect(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Verify the agent's signature over the EXACT blob, then parse. What the card must
        show is `origin` from HERE, never the relay's text."""
        if self.agent_pub is None:
            raise CredError("unpaired")
        blob = cc.b64d(request["blob"])
        fields = cc.verify_request(self.agent_pub, blob, cc.b64d(request["sig"]))
        if fields.get("agent_kid") != self.agent_kid or fields.get("suite") != cc.SUITE_NAME:
            raise CredError("bad_request")
        return fields

    def approve(self, request: Dict[str, Any], values: Dict[str, str], *, expect_origin: Optional[str] = None,
                now: Optional[float] = None) -> Dict[str, Any]:
        """The person approved (the biometric would be here): seal the chosen values and sign."""
        import time
        fields = self.inspect(request)
        if expect_origin is not None and fields["origin"] != expect_origin:
            raise CredError("origin")
        if (time.time() if now is None else now) > fields["expires"]:
            raise CredError("expired")
        return cc.seal(cc.b64d(request["blob"]), values, self.key)
