// SPDX-License-Identifier: MPL-2.0
//! `eri-files relink-seed`: prepare the native indexer (stage 6) for documents whose index rows were relinked in place.
//!
//! The index rows already exist under the key the indexer writes (`rag-relink-source --writer stage6`). What the indexer still lacks
//! for those files is (1) the extracted text of the content, so the `extract` stage finds it cached and never reads the file or
//! runs OCR (the pipeline then classifies, decides and writes the same tuple, which the index answers "unchanged"), and (2) the
//! ledger row the later delete, `.nobrain` and move handling reads (`job` stage `indexed`, the doc id in `hash`), which is
//! otherwise written only after the indexer's own first upsert.
//!
//! Input, one JSON line per document: `{"space","id","doc_id","text_file"}`. `text_file` is a path RELATIVE to `--mirror-dir`
//! (the Markdown mirror of the ingest): its body, without the front matter, is the text that was indexed. Dry run unless `apply`.
//! Nothing here reads the file store's content; a line is applied only when the item exists in the named space, is a file, has a hash.

use crate::model::parse_hex;
use crate::store::Store;
use crate::time::now_secs;
use rusqlite::params;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Component, Path};

const MAX_TEXT_BYTES: u64 = 8 << 20;

/// The text of a mirror file: the front matter (`---` ... `---`) is dropped.
pub fn mirror_body(raw: &str) -> &str {
    if let Some(rest) = raw.strip_prefix("---\n")
        && let Some(i) = rest.find("\n---\n")
    {
        return rest[i + 5..].trim_start_matches('\n');
    }
    raw
}

fn uid_of(s: &str) -> Option<[u8; 16]> {
    let h: String = s.chars().filter(|c| *c != '-').collect();
    <[u8; 16]>::try_from(parse_hex(&h)?.as_slice()).ok()
}

pub fn run(
    store: &Store,
    lines: &str,
    mirror_dir: &Path,
    apply: bool,
) -> BTreeMap<&'static str, u64> {
    let mut c: BTreeMap<&'static str, u64> = BTreeMap::new();
    let mut bump = |k: &'static str| *c.entry(k).or_insert(0) += 1;
    for line in lines.lines().filter(|l| !l.trim().is_empty()) {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            bump("bad_line");
            continue;
        };
        let s = |k: &str| v[k].as_str().unwrap_or("").to_owned();
        let (space, id, doc_id, text_file) = (s("space"), s("id"), s("doc_id"), s("text_file"));
        let rel = Path::new(&text_file);
        if doc_id.is_empty()
            || text_file.is_empty()
            || !rel.components().all(|p| matches!(p, Component::Normal(_)))
        {
            bump("bad_line");
            continue;
        }
        let Some(sp) = store.space(&space) else {
            bump("unknown_space");
            continue;
        };
        let item = uid_of(&id)
            .and_then(|u| store.get_uid(&u).ok().flatten())
            .filter(|m| m.space == sp.id && !m.is_dir && m.hash.is_some());
        let Some(item) = item else {
            bump("item_missing");
            continue;
        };
        let hash = item.hash.clone().unwrap_or_default();
        let path = mirror_dir.join(rel);
        let raw = match std::fs::File::open(&path).and_then(|f| {
            let mut b = Vec::new();
            std::io::Read::read_to_end(&mut std::io::Read::take(f, MAX_TEXT_BYTES), &mut b)?;
            Ok(b)
        }) {
            Ok(b) => String::from_utf8_lossy(&b).into_owned(),
            Err(_) => {
                bump("text_missing");
                continue;
            }
        };
        let text = mirror_body(&raw).trim();
        if text.chars().count() < 20 {
            bump("text_too_short");
            continue;
        }
        let cached = store.cached_text(&sp.volume, &hash).is_some();
        bump(if cached {
            "text_already_cached"
        } else {
            "text_to_cache"
        });
        if !apply {
            continue;
        }
        if !cached {
            if let Some(dir) = store
                .text_path(&sp.volume, &hash)
                .and_then(|p| p.parent().map(Path::to_path_buf))
            {
                let _ = std::fs::create_dir_all(dir);
            }
            if store
                .put_text(&sp.volume, &hash, text, "relink", 1.0)
                .is_err()
            {
                bump("failed");
                continue;
            }
            bump("text_cached");
        }
        let now = now_secs();
        let ok = store.writer().and_then(|w| {
            w.execute(
                "INSERT INTO job(item,stage,hash,state,created,updated) VALUES(?1,'indexed',?2,'done',?3,?3)
                 ON CONFLICT(item,stage,hash) DO UPDATE SET state='done',updated=?3",
                params![item.id, doc_id.as_bytes(), now],
            )
            .map_err(Into::into)
        });
        bump(if ok.is_ok() { "ledger_row" } else { "failed" });
    }
    c
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::mk;

    fn body(n: u32) -> String {
        format!(
            "---\ntitle: \"t\"\nsource: files\n---\n\nInvoice {n} from Acme. Amount due 9{n} EUR. VAT included.\n"
        )
    }

    #[test]
    fn front_matter_is_dropped() {
        assert_eq!(
            mirror_body(&body(1)).trim(),
            "Invoice 1 from Acme. Amount due 91 EUR. VAT included."
        );
        assert_eq!(mirror_body("no front matter"), "no front matter");
    }

    #[test]
    fn seeds_the_text_and_the_ledger_and_is_a_dry_run_by_default() {
        let (base, s, sp) = mk();
        let m =
            crate::commit::tests::put(&s, &sp, "a.pdf", b"scan bytes", &crate::model::Base::Any)
                .unwrap();
        let mirror = base.join("mirror");
        std::fs::create_dir_all(&mirror).unwrap();
        std::fs::write(mirror.join("x.md"), body(7)).unwrap();
        let line = format!(
            "{{\"space\":\"personal-alice\",\"id\":\"{}\",\"doc_id\":\"/files/alice/a.pdf\",\"text_file\":\"x.md\"}}\n\
             {{\"space\":\"personal-alice\",\"id\":\"{}\",\"doc_id\":\"/files/alice/a.pdf\",\"text_file\":\"../x.md\"}}\n\
             {{\"space\":\"nope\",\"id\":\"{}\",\"doc_id\":\"d\",\"text_file\":\"x.md\"}}\n",
            m.uid_string(),
            m.uid_string(),
            m.uid_string()
        );
        let d = run(&s, &line, &mirror, false);
        assert_eq!(
            (d["text_to_cache"], d["bad_line"], d["unknown_space"]),
            (1, 1, 1)
        );
        assert!(
            s.cached_text("main", m.hash.as_ref().unwrap()).is_none(),
            "dry run wrote nothing"
        );
        let r = run(&s, &line, &mirror, true);
        assert_eq!((r["text_cached"], r["ledger_row"]), (1, 1));
        assert!(
            s.cached_text("main", m.hash.as_ref().unwrap())
                .unwrap()
                .starts_with("Invoice 7")
        );
        // the ledger row is the one `reconcile_index` reads: the doc id is in `hash`
        let n: i64 = s
            .read(|c| {
                Ok(c.query_row(
                    "SELECT count(*) FROM job WHERE item=?1 AND stage='indexed' AND state='done' AND hash=?2",
                    params![m.id, b"/files/alice/a.pdf".as_slice()],
                    |r| r.get(0),
                )?)
            })
            .unwrap();
        assert_eq!(n, 1);
        // again: nothing new to cache, ledger unchanged
        let r2 = run(&s, &line, &mirror, true);
        assert_eq!(
            (r2.get("text_cached"), r2["text_already_cached"]),
            (None, 1)
        );
    }
}
