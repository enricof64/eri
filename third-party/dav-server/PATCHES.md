# Local patches to dav-server 0.12.1 (Apache-2.0, upstream: github.com/messense/dav-server-rs)

Vendored for the ERI Files F0 spike. Each patch is marked `ERI PATCH n` in the source.

1. `src/davpath.rs` `encode_path`: sabre/dav (Nextcloud) href encoding, lowercase hex,
   `( ) : @` left raw. Upstream encodes them and uses uppercase hex.
2. `src/davpath.rs` `normalize_path`: the "C:" drive-prefix refusal only on Windows.
3. `src/handle_props.rs`: `normalize_empty_elements: true` -> `<D:collection/>`.

Upstream proposal: make 1 configurable (encode set + hex case) and 2 platform-dependent.
Upstream unit tests that assert the old behaviour are not run here.
