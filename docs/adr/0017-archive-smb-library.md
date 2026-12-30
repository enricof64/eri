# 17. ERI Archive reads SMB shares with smbj (SMB2/3 only); jcifs-ng stays the fallback

Status: accepted for the spike (public metadata and a fake; nothing run against a real server); the dependency itself lands with slice A5 (see "What is not decided").

## Context

ERI Archive (Android, spec 1000) shows places side by side: this phone, ERI Files, and later a file server on the home network.
The spec names two protocols for file servers, WebDAV and SMB. SMB needs a client library on Android; owner decision 6 of
2026-12-25 left the choice to a short spike with fixed criteria: licence fit inside an MPL-2.0 APK, maintenance, SMB2/3 only (never
SMB1), SMB3 signing and encryption, transitive cryptography for the Gradle verification metadata, minSdk.

## Candidates, measured on 2026-12-26 from public sources

| | smbj | jcifs-ng |
|---|---|---|
| Licence | Apache-2.0 | LGPL-2.1 |
| Latest release | 0.15.0 (2026-08-21); 0.14.0 the same day | upstream `AgNO3/jcifs-ng`: last push 2026-04-18; the `codelibs/jcifs` fork pushed 2026-12-25 |
| Protocols | SMB 2.0.2 to 3.1.1; no SMB1 at all | SMB1 to 3.1.1; SMB1 is on unless switched off in the configuration |
| Signing and encryption | signing; AES-CCM and AES-GCM encryption (`withEncryptData`); DFS | signing; SMB3 encryption not checked here |
| Bytecode level | Java 8 (`options.release = 8`) | not checked |
| Runtime dependencies (POM of 0.15.0) | `slf4j-api`, `bcprov-jdk18on`, `mbassador`, `asn-one` | not checked |
| Licences of those | BouncyCastle licence (MIT style) and Apache-2.0 (asn-one) from their POMs; `mbassador` and `slf4j-api` to be confirmed in A5 | not checked |

Licence fit. Apache-2.0 is compatible with MPL-2.0 and with distribution in an APK, with only a notice to carry. LGPL-2.1 on an
Android APK is the awkward case: the user must be able to replace the library, and R8 shrinks and repackages it into the one
dex, so the safe route is a separate, unshrunk module plus an offer of the object files. That is a cost jcifs-ng makes us pay
and smbj does not.

SMB1. jcifs-ng supports SMB1 and relies on its configuration to leave it off (to be confirmed in its documentation if the fallback is ever used); a mistake in that configuration would be a downgrade path. smbj has no SMB1 code, so the rule "never SMB1" holds by construction. The app also checks it itself (below), because a
rule that lives only in a dependency is invisible to a reviewer.

Cryptography on Android. NTLM needs MD4 and a few primitives that the platform's providers do not give; smbj ships `bcprov-jdk18on` for that (its POM). It is the one transitive artefact that needs its checksums in
`apps/brain-android/gradle/verification-metadata.xml`, with its siblings; nothing else in the list is native. minSdk: Java 8 bytecode; the library has not been run on a device in this spike, so A5 starts with
Android lint's `NewApi` check and a run against a test server on the home network.

## Decision

1. **Use smbj** for the SMB connector. It is Apache-2.0, has no SMB1, keeps a recent release line, and its model (session,
   share, directory listing, file read) maps one to one on the app's `ArchiveSource`.
2. **jcifs-ng is the fallback**, used only if smbj fails against a server the owner needs that we cannot make it talk to.
   Using it would mean an unshrunk LGPL module and a new ADR.
3. **SMB1 is refused in the app**, whatever the library offers: the place configuration carries a minimum dialect and
   `SmbConfig.check` rejects anything below SMB 2.0.2 before a connection is attempted.
4. **Encryption is a switch the person can require** (`requireEncryption`) and signing is never turned off. A share on a
   server that cannot do SMB3 encryption is reachable with signing alone, and the screen says so in words.
5. **The connector is read-only first**: browse and open. Copy, move and delete are the later slices, and the trash of the
   app (slice A8) is what protects a local file, not anything the SMB side does.
6. **Secrets**: the password goes in the Keystore (`KeystoreSecretStorage`) like the ERI Files token, never in settings,
   logs, intents or crash reports. The host is typed by the person; the code and its tests carry invented names only.
7. **A flag keeps it dark**: `SmbFeature.enabled` is false in every build until A5 ships with a screen.

## What the spike delivers

- `SmbSource` (read-only `ArchiveSource`) over a narrow `SmbShare` interface, so the screens and the contract tests do not know
  which library is behind it; `SmbConfig` with the SMB1 refusal and the host and share name checks; the mapping from library
  failures to the `BrowseProblem` set (`UNREACHABLE` is new).
- Tests against a fake `SmbShare` (no network, invented names).

## What is not decided

- The smbj adapter (about 60 lines: `SMBClient` with `SmbConfig.builder().withDialects(...)`, `Session`, `DiskShare.list`) and the
  dependency with its verification metadata and R8 rules are slice A5. They are not in the spike on purpose: adding a library
  to `verification-metadata.xml` belongs in a PR of its own that can be reviewed as a supply-chain change.
- Kerberos, guest access and SMB over QUIC. The first connector uses a user name and a password (NTLMv2 inside the SMB3
  signed channel).
- Discovery of servers on the network (mDNS and NetBIOS). The person types the address.

## Update 2026-12-30 (slice A5)

The part of A5 that needs no dependency is in: `SmbShareRw` (read, write, make folder, delete, rename, library-neutral), `SmbRemote` (the
`RemoteSource` the screens use for every file server) and the SMB form of the Add a place screen, behind `SmbFeature.available` (the flag
and a connector). The smbj adapter, the dependency and its checksums are still to come in their own PR, as decided above: the adapter is
`SmbFeature.connector`, a function from host, share, user and password to an `SmbShareRw`.
