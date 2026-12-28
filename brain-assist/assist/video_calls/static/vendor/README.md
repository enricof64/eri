# `vendor/`: the LiveKit browser client, served from here (no CDN)

| File | Version | Licence | Origin |
|---|---|---|---|
| `livekit-client.umd.js` | 2.26.3 | Apache-2.0 | `npm pack livekit-client@2.26.3`, `dist/livekit-client.umd.js`, unchanged |
| `livekit-client.e2ee.worker.js` | 2.26.3 | Apache-2.0 | same package, `dist/livekit-client.e2ee.worker.js`, unchanged (the classic worker the UMD page starts) |
| `LICENSE-livekit-client` | 2.26.3 | Apache-2.0 | same package, `LICENSE` |

Tarball integrity (npm): `sha512-KCSbg8+TLPjTMmGRs2orkpnqigpRheJO6l/gBmhjYDfUj6owe2uRi8T9eRUdKpen4uQ5u/Qb+9sZ8ckEvtJ39g==`.
sha256 (first 16 hex): `livekit-client.umd.js d82d9d2075fd0b0d`, `livekit-client.e2ee.worker.js b9c34b2be6bfcc21`.
The page's CSP allows scripts and workers from this origin only, so nothing here is fetched from a third party.
