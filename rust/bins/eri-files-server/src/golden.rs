// SPDX-License-Identifier: MPL-2.0
//! `golden-check`: the href test of the cutover, runnable on a list of REAL `doc_id`s without any of
//! their content.
//!
//! Input: a file with one `doc_id` per line (the hrefs the RAG holds for `source=nextcloud`), kept
//! outside the repository. The check lays down an empty file for each one under a throw-away work
//! volume, serves that tree through the compat root, walks it the way the ingest does (PROPFIND
//! `Depth: 1`, the same properties, the same namespace-aware extraction of href / collection) and compares:
//! every `doc_id` must come back byte for byte. One changed character means "stale" and a re-embedding
//! of that document at the cutover.

use crate::{App, config::Config};
use eri_files_core::compat::Compat;
use eri_files_core::scan::ScanOpts;
use eri_files_core::{Store, StoreConfig, httpc};
use std::collections::{BTreeSet, HashSet};
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

const PREFIX: &str = "/remote.php/dav/files/";

#[derive(Debug, Default)]
pub struct Report {
    pub ids: usize,
    pub identical: usize,
    pub missing: usize,
    /// Files the walk shows that are not in the list: the owner-side view of shared folders, or files
    /// the RAG never indexed. Not an error: the cutover only needs every listed id back.
    pub extra: usize,
    pub skipped_non_utf8: usize,
    /// Ids that live under a share: reachable only through the mount table.
    pub under_mounts: usize,
    pub propfinds: usize,
    pub without_etag_or_mtime: usize,
    pub first_missing: Vec<String>,
}

fn decode(s: &str) -> Vec<u8> {
    eri_files_core::nchref::decode(s)
}

/// One `<response>` of a multistatus body: (href as the server serialised it, is a collection,
/// has a `getetag`, has a `getlastmodified`).
pub type Entry = (String, bool, bool, bool);

const DAV: &str = "DAV:";

fn is(e: &xmltree::Element, local: &str) -> bool {
    e.name == local && e.namespace.as_deref() == Some(DAV)
}

fn kids<'a>(e: &'a xmltree::Element, local: &'a str) -> impl Iterator<Item = &'a xmltree::Element> {
    e.children
        .iter()
        .filter_map(xmltree::XMLNode::as_element)
        .filter(move |c| is(c, local))
}

/// The responses of a multistatus body, matched by NAMESPACE (`DAV:`), never by the prefix the
/// server chose: `<d:response>`, `<D:response>` and `<response xmlns="DAV:">` are the same thing.
/// The twin of `ingest_core.sources.nextcloud.propfind_entries`; both read the cases of
/// `shared/ingest-golden/vectors.json` (T2). The href keeps the server's escaping (`&amp;` stays
/// `&amp;`: it is the doc_id). A property counts only inside a `200` propstat. An answer that is
/// not a well-formed `DAV:` multistatus is an error, never "no files".
pub fn parse_multistatus(body: &str) -> Result<Vec<Entry>, String> {
    let root = xmltree::Element::parse(body.as_bytes())
        .map_err(|e| format!("the PROPFIND answer is not well-formed XML: {e}"))?;
    if !is(&root, "multistatus") {
        return Err("the PROPFIND answer is not a DAV: multistatus".into());
    }
    let mut out = Vec::new();
    for resp in kids(&root, "response") {
        let Some(href) = kids(resp, "href")
            .next()
            .and_then(xmltree::Element::get_text)
        else {
            continue;
        };
        if href.is_empty() {
            continue;
        }
        let (mut coll, mut etag, mut lm) = (false, false, false);
        for ps in kids(resp, "propstat") {
            let ok = kids(ps, "status")
                .next()
                .and_then(xmltree::Element::get_text)
                .is_none_or(|s| s.contains(" 200"));
            if !ok {
                continue;
            }
            for prop in kids(ps, "prop") {
                for el in prop
                    .children
                    .iter()
                    .filter_map(xmltree::XMLNode::as_element)
                {
                    if el.namespace.as_deref() != Some(DAV) {
                        continue;
                    }
                    match el.name.as_str() {
                        "resourcetype" => coll |= kids(el, "collection").next().is_some(),
                        "getetag" => etag = true,
                        "getlastmodified" => lm = true,
                        _ => {}
                    }
                }
            }
        }
        out.push((
            href.replace('&', "&amp;")
                .replace('<', "&lt;")
                .replace('>', "&gt;"),
            coll,
            etag,
            lm,
        ));
    }
    Ok(out)
}

/// The folder shares (user to user) of a Nextcloud, read from a private TSV the operator extracts
/// (`share_type, share_with, uid_owner, file_target, path, permissions, item_type`): each one is a
/// mount of the recipient's namespace onto the owner's folder.
fn read_shares(p: &Path) -> Result<Vec<eri_files_core::compat::Mount>, String> {
    let split = |s: &str| -> Vec<String> {
        s.split('/')
            .filter(|c| !c.is_empty())
            .map(str::to_owned)
            .collect()
    };
    let mut out = Vec::new();
    for l in std::fs::read_to_string(p)
        .map_err(|e| format!("shares: {e}"))?
        .lines()
    {
        let f: Vec<&str> = l.split('\t').collect();
        if f.len() < 7 || f[0] != "0" || f[6] != "folder" {
            continue;
        }
        // `oc_filecache.path` is relative to the owner's home storage: `files/<folder>/...`
        let Some(inner) = f[4].strip_prefix("files/") else {
            continue;
        };
        let perm: u32 = f[5].parse().unwrap_or(1);
        out.push(eri_files_core::compat::Mount {
            alias: f[1].to_owned(),
            at: split(f[3]),
            // the owner's alias for now; run() swaps in the synthetic space name
            space: f[2].to_owned(),
            to: split(inner),
            readonly: perm & 2 == 0,
        });
    }
    Ok(out)
}

pub fn run(
    ids_path: &Path,
    work: &Path,
    cfg: &Config,
    shares: Option<&Path>,
) -> Result<Report, String> {
    let text = std::fs::read_to_string(ids_path).map_err(|e| format!("ids: {e}"))?;
    let ids: BTreeSet<String> = text
        .lines()
        .filter(|l| l.starts_with(PREFIX))
        .map(str::to_owned)
        .collect();
    let mut rep = Report {
        ids: ids.len(),
        ..Report::default()
    };
    let mounts = match shares {
        Some(p) => read_shares(p)?,
        None => Vec::new(),
    };
    let mut under_mounts = 0_usize;
    let _ = std::fs::remove_dir_all(work);
    let store = Arc::new(
        Store::open(
            vec![("golden".into(), work.to_path_buf())],
            StoreConfig::default(),
        )
        .map_err(|e| e.to_string())?,
    );
    let mut aliases: Vec<String> = Vec::new();
    let mut compat = Compat::default();
    for id in &ids {
        let raw = decode(&id[PREFIX.len()..]);
        let Ok(path) = String::from_utf8(raw) else {
            rep.skipped_non_utf8 += 1;
            continue;
        };
        let mut comps: Vec<&str> = path.split('/').filter(|c| !c.is_empty()).collect();
        if comps.is_empty() {
            continue;
        }
        let mut alias = comps.remove(0).to_owned();
        // an id under a share lives physically in the OWNER's tree, reached through a mount
        let moved: Option<Vec<String>> = mounts.iter().find_map(|m| {
            let rest: Vec<&str> = comps.clone();
            (m.alias == alias
                && rest.len() >= m.at.len()
                && rest[..m.at.len()].iter().zip(&m.at).all(|(a, b)| a == b))
            .then(|| {
                let mut v = m.to.clone();
                v.extend(rest[m.at.len()..].iter().map(|s| (*s).to_owned()));
                v.insert(0, m.space.clone());
                v
            })
        });
        let owned: Vec<String>;
        if let Some(mv) = moved {
            under_mounts += 1;
            alias = mv[0].clone();
            owned = mv[1..].to_vec();
            comps = owned.iter().map(String::as_str).collect();
        }
        let idx = if let Some(i) = aliases.iter().position(|a| *a == alias) {
            i
        } else {
            aliases.push(alias.clone());
            let n = format!("g{}", aliases.len() - 1);
            store
                .add_space(&n, "personal", &n, "golden", None)
                .map_err(|e| e.to_string())?;
            compat.aliases.insert(alias.clone(), n);
            aliases.len() - 1
        };
        let sp = store.space(&format!("g{idx}")).ok_or("space")?;
        let mut p = sp.root.clone();
        for c in &comps {
            p.push(c);
        }
        if let Some(d) = p.parent() {
            std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
        }
        std::fs::File::create(&p).map_err(|e| format!("{e}"))?;
    }
    rep.under_mounts = under_mounts;
    for m in &mounts {
        for a in [&m.alias, &m.space] {
            if !aliases.contains(a) {
                aliases.push(a.clone());
                let n = format!("g{}", aliases.len() - 1);
                store
                    .add_space(&n, "personal", &n, "golden", None)
                    .map_err(|e| e.to_string())?;
                compat.aliases.insert(a.clone(), n);
            }
        }
        let mut mm = m.clone();
        mm.space = compat.aliases.get(&m.space).cloned().unwrap_or_default();
        compat.mounts.push(mm);
    }
    compat.mounts.sort_by_key(|m| std::cmp::Reverse(m.at.len()));
    for sp in store.spaces() {
        store
            .scan_space(
                &sp,
                &ScanOpts {
                    hash: false,
                    guard: false,
                    ..ScanOpts::default()
                },
            )
            .map_err(|e| e.to_string())?;
    }
    let token = crate::auth::new_token().map_err(|e| e.to_string())?;
    store
        .add_device("golden", "all", &token)
        .map_err(|e| e.to_string())?;
    let app = Arc::new(App::new(store, cfg.clone(), compat));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    let found: HashSet<String> = rt.block_on(async {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0")
            .await
            .map_err(|e| e.to_string())?;
        let addr = l.local_addr().map_err(|e| e.to_string())?;
        let a2 = app.clone();
        tokio::spawn(async move {
            let _ = axum::serve(l, crate::router(a2, false)).await;
        });
        let (aliases2, tok) = (aliases.clone(), token.clone());
        let (found, n, bad) =
            tokio::task::spawn_blocking(move || walk(&format!("http://{addr}"), &aliases2, &tok))
                .await
                .map_err(|e| e.to_string())??;
        rep.propfinds = n;
        rep.without_etag_or_mtime = bad;
        Ok::<_, String>(found)
    })?;
    rep.identical = ids.iter().filter(|i| found.contains(*i)).count();
    rep.missing = rep.ids - rep.skipped_non_utf8 - rep.identical;
    rep.extra = found.iter().filter(|f| !ids.contains(*f)).count();
    rep.first_missing = ids
        .iter()
        .filter(|i| !found.contains(*i))
        .take(3)
        .map(|i| format!("(len {}) {}", i.len(), eri_obs::clip(i, 0)))
        .collect();
    if std::env::var_os("ERI_FILES_GOLDEN_VERBOSE").is_some() {
        for e in found.iter().filter(|f| !ids.contains(*f)).take(8) {
            eprintln!("extra: {e}");
        }
        for e in ids.iter().filter(|i| !found.contains(*i)).take(4) {
            eprintln!("missing: {e}");
        }
    }
    drop(app);
    let _ = std::fs::remove_dir_all(work);
    Ok(rep)
}

/// The ingest's walk: PROPFIND Depth 1 per folder, files collected by the href as it came back.
fn walk(
    base: &str,
    aliases: &[String],
    token: &str,
) -> Result<(HashSet<String>, usize, usize), String> {
    let body = "<?xml version=\"1.0\"?><d:propfind xmlns:d=\"DAV:\" xmlns:nc=\"http://nextcloud.org/ns\"><d:prop><d:getetag/><d:resourcetype/><d:getlastmodified/><nc:system-tags/></d:prop></d:propfind>";
    let auth = format!("Bearer {token}");
    let (mut found, mut queue, mut seen) = (HashSet::new(), Vec::new(), HashSet::new());
    let (mut n, mut bad) = (0, 0);
    for a in aliases {
        queue.push(format!(
            "{PREFIX}{}/",
            eri_files_core::nchref::encode_path(a.as_bytes())
        ));
    }
    while let Some(cur) = queue.pop() {
        if !seen.insert(cur.trim_end_matches('/').to_owned()) {
            continue;
        }
        let r = httpc::request(
            "PROPFIND",
            &format!("{base}{cur}"),
            &[
                ("Depth", "1"),
                ("Content-Type", "application/xml"),
                ("Authorization", &auth),
            ],
            body.as_bytes(),
            Duration::from_secs(60),
            256 << 20,
        )?;
        n += 1;
        if r.status != 207 {
            return Err(format!(
                "PROPFIND {} answered {}",
                eri_obs::clip(&cur, 60),
                r.status
            ));
        }
        let entries = parse_multistatus(&r.text())
            .map_err(|e| format!("PROPFIND {}: {e}", eri_obs::clip(&cur, 60)))?;
        for (href, is_dir, etag, lm) in entries {
            if href.trim_end_matches('/') == cur.trim_end_matches('/') {
                continue;
            }
            if is_dir {
                queue.push(href);
            } else {
                if !(etag && lm) {
                    bad += 1;
                }
                found.insert(href);
            }
        }
    }
    Ok((found, n, bad))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The tree is built from invented names covering every class of character the real encoding
    /// rule distinguishes (found on the real index in F0): `( ) : @` raw, hex lowercase, `'` `&` `+`
    /// `%` `#` encoded, non-ASCII, and a segment that starts with `X:`.
    pub fn synthetic_ids() -> Vec<String> {
        let names = [
            "Documents/Report (final) v2.pdf",
            "Documents/Tom & Jerry's Café.md",
            "Documents/100% sure + more #1.txt",
            "Photos/2026/IMG_0001.jpg",
            "Photos/2026/été à la plage 🙂.png",
            "Notes/x:y@z.txt",
            "Notes/A&amp;B.md",
            "Shared/Projet ‘Alpha’/doc.txt",
            "Tax/2026/déclaration [copie].pdf",
            "Tax/a=b;c,d.txt",
            "Notes/dollar$ sign!.txt",
        ];
        names
            .iter()
            .map(|n| {
                format!(
                    "{PREFIX}alice/{}",
                    eri_files_core::nchref::encode_path(n.as_bytes())
                )
            })
            .collect()
    }

    #[test]
    fn synthetic_hrefs_survive_the_walk_byte_for_byte() {
        let base = std::env::var_os("ERI_FILES_TEST_TMP")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
            .join(format!("erif-golden-{}", std::process::id()));
        std::fs::create_dir_all(&base).unwrap();
        let ids = base.join("ids.txt");
        std::fs::write(&ids, synthetic_ids().join("\n")).unwrap();
        let cfg = Config::from_source(&[("ERI_FILES_VOLUMES", "golden=/unused")][..]).unwrap();
        let r = run(&ids, &base.join("work"), &cfg, None).unwrap();
        assert_eq!(
            (
                r.ids,
                r.identical,
                r.missing,
                r.extra,
                r.without_etag_or_mtime
            ),
            (11, 11, 0, 0, 0),
            "{r:?}"
        );
        std::fs::remove_dir_all(&base).ok();
    }

    #[test]
    fn a_share_lives_at_the_recipients_path_through_the_mount_table() {
        use eri_files_core::compat::Compat;
        let base = std::env::var_os("ERI_FILES_TEST_TMP")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
            .join(format!("erif-mount-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let store = Arc::new(
            Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap(),
        );
        let a = store
            .add_space("personal-alice", "personal", "alice", "main", None)
            .unwrap();
        store
            .add_space("personal-bob", "personal", "bob", "main", None)
            .unwrap();
        for p in [
            "Projects/Shared/doc (1).txt",
            "Projects/Shared/sub/x&y.txt",
            "Private/secret.txt",
        ] {
            let f = a.root.join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(&f, b"x").unwrap();
        }
        for sp in store.spaces() {
            store.scan_space(&sp, &ScanOpts::default()).unwrap();
        }
        let compat = Compat::from_json(r#"{"aliases":{"alice":"personal-alice","bob":"personal-bob"},"mounts":[{"alias":"bob","at":"Shared","space":"personal-alice","to":"Projects/Shared","readonly":true}]}"#).unwrap();
        let token = crate::auth::new_token().unwrap();
        store.add_device("bob", "bob", &token).unwrap();
        let cfg = Config::from_source(&[("ERI_FILES_VOLUMES", "main=/unused")][..]).unwrap();
        let app = Arc::new(App::new(store, cfg, compat));
        let rt = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = l.local_addr().unwrap();
            let a2 = app.clone();
            tokio::spawn(async move {
                let _ = axum::serve(l, crate::router(a2, false)).await;
            });
            let t2 = token.clone();
            tokio::task::spawn_blocking(move || {
                let base_url = format!("http://{addr}");
                let (found, _, _) = walk(&base_url, &["bob".to_owned()], &t2).unwrap();
                let mut got: Vec<String> = found.into_iter().collect();
                got.sort();
                assert_eq!(
                    got,
                    [
                        "/remote.php/dav/files/bob/Shared/doc%20(1).txt",
                        "/remote.php/dav/files/bob/Shared/sub/x%26y.txt"
                    ]
                );
                let auth = format!("Bearer {t2}");
                // the share is read-only, and bob cannot reach alice's own namespace
                let put = |u: &str| {
                    httpc::request(
                        "PUT",
                        &format!("{base_url}{u}"),
                        &[("Authorization", &auth)],
                        b"z",
                        Duration::from_secs(5),
                        1000,
                    )
                    .unwrap()
                    .status
                };
                assert_eq!(put("/remote.php/dav/files/bob/Shared/new.txt"), 403);
                assert_eq!(put("/remote.php/dav/files/bob/Own.txt"), 201);
                let get = |u: &str| {
                    httpc::request(
                        "GET",
                        &format!("{base_url}{u}"),
                        &[("Authorization", &auth)],
                        b"",
                        Duration::from_secs(5),
                        1000,
                    )
                    .unwrap()
                    .status
                };
                assert_eq!(get("/remote.php/dav/files/alice/Private/secret.txt"), 403);
                assert_eq!(get("/dav/personal-alice/Private/secret.txt"), 404);
                assert_eq!(get("/remote.php/dav/files/bob/Shared/doc%20(1).txt"), 200);
            })
            .await
            .unwrap();
        });
        std::fs::remove_dir_all(&base).ok();
    }

    /// The Python and the Rust parser read the SAME cases (`shared/ingest-golden/vectors.json`, T2):
    /// default namespace, any prefix, `200`/`404` propstats, and answers that are not a listing.
    #[test]
    fn multistatus_parser_agrees_with_the_shared_golden_vectors() {
        let p = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../shared/ingest-golden/vectors.json");
        let v: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(p).expect("vectors.json")).unwrap();
        let cases = v["T2"].as_array().expect("T2");
        assert!(
            cases.len() >= 7,
            "the default-namespace and broken cases are there"
        );
        let (mut listings, mut errors) = (0, 0);
        for c in cases {
            let body = c["in"]["body"].as_str().unwrap();
            if c["out"].is_object() {
                assert!(
                    parse_multistatus(body).is_err(),
                    "must be rejected: {body:?}"
                );
                errors += 1;
                continue;
            }
            let got = parse_multistatus(body).unwrap();
            let want = c["out"].as_array().unwrap();
            assert_eq!(got.len(), want.len(), "{body}");
            for (g, w) in got.iter().zip(want) {
                assert_eq!(g.0, w["href"].as_str().unwrap());
                assert_eq!(g.1, w["is_dir"].as_bool().unwrap(), "{}", g.0);
                assert_eq!(g.3, !w["lastmodified"].is_null(), "{}", g.0);
            }
            listings += 1;
        }
        assert!(listings >= 3 && errors >= 4, "{listings} {errors}");
    }
}
