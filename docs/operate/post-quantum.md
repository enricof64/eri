# Post-quantum cryptography

Status on 2026-12-04. The goal is to be protected against "harvest now, decrypt later" (someone records encrypted traffic today and breaks it with a quantum computer in the future) without breaking any client. Everything below is **hybrid**: a classical exchange (X25519) combined with ML-KEM (FIPS 203), with the classical algorithm kept as a fallback. Nothing is post-quantum only.

## What matters, in order

1. **Key exchange** (TLS, SSH, VPN): recorded today, broken later. This is where hybrid ML-KEM is deployed and it is mostly automatic.
2. **Long-lived encrypted data at rest**: symmetric AES-256 and SHA-2 are not broken by a quantum computer in practice (Grover halves the bit strength), so 256-bit keys are the requirement.
3. **Signatures** (JWT, certificates, update signing): a forged signature needs a quantum computer *at verification time*, so there is no harvest-now risk. Low urgency, and the standards and libraries are not ready.

## What ERI does today

| Area | State |
|---|---|
| TLS in front of ERI (reverse proxy) | Hybrid `X25519MLKEM768` is negotiated by default when the proxy is built with Go 1.24 or later (Caddy 2.10+ releases) or OpenSSL 3.5 or later. Check it with `openssl s_client -groups X25519MLKEM768 -connect HOST:443 -servername HOST` (OpenSSL 3.5+): the output says `Negotiated TLS1.3 group: X25519MLKEM768`. |
| Cloudflare Tunnel / proxy | Cloudflare terminates TLS with the hybrid group for browsers that offer it, and Cloudflare Tunnel uses it between `cloudflared` and Cloudflare. |
| SSH | OpenSSH 10 prefers `mlkem768x25519-sha256` by default; OpenSSH 9.x uses `sntrup761x25519-sha512`. Check with `ssh -vv HOST true 2>&1 \| grep 'kex: algorithm'`. |
| VPN (WireGuard / Tailscale) | Plain WireGuard is **not** post-quantum. Tailscale 1.106 and later adds an ML-KEM-768 step automatically between two peers that both run 1.106+. Keep every device updated. |
| Mobile apps | iOS 26 and later negotiate `X25519MLKEM768` in URLSession by default. On Android it depends on the platform TLS provider version; verify on a device. |
| Secrets stored by the server | Sealed with **AES-256-GCM** (see below). |
| Backups (restic) | AES-256 with Poly1305; the transfer goes over SSH. |

## Sealed secrets and crypto-agility

Tokens, API keys and client secrets stored by brain-assist are sealed as `eri.v1.<base64url(nonce || ciphertext || tag)>`:

- AES-256-GCM; the key is derived with HKDF-SHA256 from the configured key (`MCP_SECRET_KEY` or `MCP_SECRET_KEY_FILE`), so the configured key is never used directly and a 32-byte key always yields a 256-bit cipher key.
- The prefix is the **algorithm identifier**. A future scheme gets a new prefix (`eri.v2.`); the reader dispatches on it, so old and new values coexist and a migration can be done row by row.
- Values written before this change are Fernet tokens (AES-128-CBC with HMAC). They are still read, and are re-sealed in the new format the next time they are written. Rolling back to an older image cannot read values sealed in the new format: take a database backup before deploying.
- Other stores already use AES-256-GCM with 32-byte keys, key identifiers and a version in the additional authenticated data (connector secrets, project secrets, per-user health data).

## What is not post-quantum yet, and why

| Item | Why | Plan |
|---|---|---|
| Web Push / UnifiedPush payload encryption (RFC 8291, ECDH P-256) | The RFC fixes the algorithm; no post-quantum variant exists. The payloads are short notifications. | Follow the IETF; no change until a standard exists. |
| Certificates of public sites | No public CA may issue ML-DSA certificates yet; browsers are moving to Merkle Tree Certificates (IETF PLANTS), with production CAs expected from 2027. | Stay on ECDSA; switch when the CA used by the deployment offers the new certificate type. Key exchange is already hybrid regardless. |
| JWT verification (RS256, ES256, EdDSA in `auth_providers.py`) | Signatures chosen by the identity provider; JOSE/COSE ML-DSA is not final. Tokens are short-lived. | Add ML-DSA to the allow-list when the specification is final and the provider issues it. |
| Credential hand-off (HPKE with X25519, Ed25519 identity) | Envelopes are one-shot and short-lived. | Move to a hybrid HPKE suite when the `cryptography` library ships one. |
| Update signing for the CLI (Ed25519) | Not exposed to harvest-now. | Add an ML-DSA co-signature (both must verify) once the Node.js LTS in use supports ML-DSA verification. |
| Matrix and WhatsApp end-to-end encryption | Defined by those protocols. | Follow upstream. |

## Rules for new code

- Use a vetted library (`cryptography`, platform APIs). No home-made primitives.
- Symmetric keys: 256 bits. Hashes: SHA-256 or better.
- Store an algorithm identifier next to every sealed or signed value, and bind context (owner, field) in the authenticated data.
- Hybrid only: never replace a classical algorithm with a post-quantum one alone.

## Standards status (2026-12)

FIPS 203 (ML-KEM), 204 (ML-DSA) and 205 (SLH-DSA) are final (August 2024). FIPS 206 (FN-DSA) and the HQC standard (FIPS 207) are still drafts. Check <https://csrc.nist.gov/projects/post-quantum-cryptography> before relying on this table.
