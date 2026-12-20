// SPDX-License-Identifier: MPL-2.0
//! `gen-corpus` and `eval-classify`: the measuring tools of the classification criterion.
//!
//! The synthetic corpus is invented text (made-up organisations, no real person or company) with the
//! right answers in `labels.csv`, so the pipeline can be measured without any real document. The same
//! `eval-classify` runs on a folder of real documents with a labels file the owner writes: it adopts
//! the folder IN PLACE through a work volume (the folder is only read), runs the pipeline, compares
//! the answers, and proves that no file was moved, renamed or touched.

use eri_files_core::model::Actor;
use eri_files_core::scan::ScanOpts;
use eri_files_core::{Store, StoreConfig};
use std::collections::HashMap;
use std::path::{Path, PathBuf};

struct Lcg(u64);
impl Lcg {
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0 >> 33
    }
    fn pick<'a, T>(&mut self, v: &'a [T]) -> &'a T {
        &v[usize::try_from(self.next()).unwrap_or(0) % v.len()]
    }
}

const CORRESPONDENTS: [&str; 12] = [
    "Northwind Energy",
    "Contoso Insurance",
    "Fabrikam Bank",
    "Tailspin Telecom",
    "Wingtip Medical Centre",
    "Adventure Works",
    "Litware Payroll",
    "Lucerne Publishing",
    "Proseware Water",
    "Alpine Ski Club",
    "Margie Travel",
    "Coho Winery",
];

/// (doc type, keywords the rules know, filler sentences without any keyword)
const KINDS: [(&str, [&str; 4], &str); 8] = [
    (
        "invoice",
        ["Invoice number", "Total due", "VAT 22%", "Fattura"],
        "Thank you for your business.",
    ),
    (
        "payslip",
        ["Payslip", "Net pay", "Gross salary", "Busta paga"],
        "Employee number on file.",
    ),
    (
        "contract",
        ["Agreement", "the parties", "signed by", "clause 4"],
        "Effective from the date below.",
    ),
    (
        "bank statement",
        ["Bank statement", "IBAN", "balance", "Estratto conto"],
        "Transactions listed chronologically.",
    ),
    (
        "insurance",
        [
            "Insurance policy",
            "premium",
            "policy number",
            "Assicurazione",
        ],
        "Coverage as described in the annex.",
    ),
    (
        "utility bill",
        ["Electricity", "kWh", "bolletta", "consommation"],
        "Meter reading taken last month.",
    ),
    (
        "medical",
        ["Prescription", "patient", "diagnosis", "ordonnance"],
        "Follow up in six weeks.",
    ),
    (
        "receipt",
        ["Receipt", "paid", "scontrino", "reçu"],
        "Keep this slip for returns.",
    ),
];

fn civil(y: i64, m: i64, d: i64) -> String {
    format!("{y:04}-{m:02}-{d:02}")
}

/// Write `count` documents and `labels.csv` into `out`. Roughly one in six is deliberately weak
/// (a single keyword) so the measurement is not a trivial 100%.
pub fn generate(out: &Path, count: usize, seed: u64) -> std::io::Result<()> {
    std::fs::create_dir_all(out)?;
    let mut r = Lcg(seed ^ 0x9e37_79b9);
    let mut labels = String::from("file,doc_type,correspondent\n");
    for i in 0..count {
        let (ty, kws, filler) = *r.pick(&KINDS);
        let corr = *r.pick(&CORRESPONDENTS);
        let weak = r.next().is_multiple_of(6);
        let mut text = format!("{corr}\n");
        let hits = if weak { 1 } else { 3 };
        for k in kws.iter().take(hits) {
            text.push_str(&format!("{k}: {}\n", r.next() % 9000 + 100));
        }
        text.push_str(filler);
        text.push('\n');
        text.push_str(&format!(
            "Date {}\n",
            civil(
                2026,
                i64::try_from(r.next() % 12).unwrap_or(0) + 1,
                i64::try_from(r.next() % 27).unwrap_or(0) + 1
            )
        ));
        if r.next().is_multiple_of(3) {
            text.push_str(&format!(
                "Due date: {}\n",
                civil(
                    2027,
                    i64::try_from(r.next() % 12).unwrap_or(0) + 1,
                    i64::try_from(r.next() % 27).unwrap_or(0) + 1
                )
            ));
        }
        let name = format!("doc-{i:04}.txt");
        std::fs::write(out.join(&name), text)?;
        labels.push_str(&format!("{name},{ty},{corr}\n"));
    }
    std::fs::write(out.join("labels.csv"), labels)
}

pub struct Eval {
    pub total: usize,
    pub type_ok: usize,
    pub corr_ok: usize,
    pub review: usize,
    /// Labelled files the pipeline could not read (Office formats, empty scans, no OCR service): they count
    /// as misses above, and are listed here so the owner can tell "wrong" from "not read".
    pub unread: usize,
    pub tree_changed: usize,
    pub per_type: Vec<(String, usize, usize)>,
}

/// `file,doc_type,correspondent` with the second and third columns empty, one row per file below `dir`:
/// the sheet the owner fills in for `eval-classify`.
pub fn labels_template(dir: &Path, out: &Path) -> std::io::Result<usize> {
    let mut names: Vec<String> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            if e.metadata().is_ok_and(|m| m.is_file()) {
                let n = e.file_name().to_string_lossy().into_owned();
                if !n.contains(',') && !n.contains('"') && !n.contains('\n') && !n.starts_with('.')
                {
                    names.push(n);
                }
            }
        }
    }
    names.sort();
    let mut csv = String::from("file,doc_type,correspondent\n");
    for n in &names {
        csv.push_str(&format!("{n},,\n"));
    }
    std::fs::write(out, csv)?;
    Ok(names.len())
}

/// (name, inode, size, mtime_ns) of every entry: any move, rename or rewrite changes it.
fn tree_snapshot(root: &Path) -> Vec<(String, u64, u64, i64)> {
    use std::os::unix::fs::MetadataExt;
    let mut v = Vec::new();
    let mut st = vec![root.to_path_buf()];
    while let Some(d) = st.pop() {
        if let Ok(rd) = std::fs::read_dir(&d) {
            for e in rd.flatten() {
                if let Ok(md) = e.metadata() {
                    v.push((
                        e.path().display().to_string(),
                        md.ino(),
                        md.len(),
                        md.mtime() * 1_000_000_000 + md.mtime_nsec(),
                    ));
                    if md.is_dir() {
                        st.push(e.path());
                    }
                }
            }
        }
    }
    v.sort();
    v
}

/// Adopt `dir` in place (through a work volume under `work`, which must be on the same filesystem),
/// run the pipeline with `cfg`, compare with `labels` (`file,doc_type,correspondent`).
pub fn evaluate(
    dir: &Path,
    labels: &Path,
    work: &Path,
    cfg: &crate::config::Config,
    seed_correspondents: bool,
) -> Result<Eval, String> {
    let truth: Vec<(String, String, String)> = std::fs::read_to_string(labels)
        .map_err(|e| format!("labels: {e}"))?
        .lines()
        .skip(1)
        .filter_map(|l| {
            let mut p = l.splitn(3, ',');
            Some((
                p.next()?.trim().to_owned(),
                p.next()?.trim().to_lowercase(),
                p.next()?.trim().to_owned(),
            ))
        })
        .collect();
    let before = tree_snapshot(dir);
    let vol: PathBuf = work.to_path_buf();
    let store = Store::open(
        vec![("eval".into(), vol)],
        StoreConfig {
            auto_jobs: true,
            ..StoreConfig::default()
        },
    )
    .map_err(|e| e.to_string())?;
    let sp = store
        .add_space_at("eval", "personal", "eval", "eval", None, Some(dir))
        .map_err(|e| e.to_string())?;
    if seed_correspondents {
        for (_, _, c) in &truth {
            store
                .taxonomy_add("correspondent", c)
                .map_err(|e| e.to_string())?;
        }
    }
    store
        .scan_space(
            &sp,
            &ScanOpts {
                enqueue: true,
                actor: Actor::new("eval"),
                ..ScanOpts::default()
            },
        )
        .map_err(|e| e.to_string())?;
    let pipe = crate::runner::build_pipeline(cfg);
    pipe.run_all(&store, 1_000_000).map_err(|e| e.to_string())?;
    let mut got: HashMap<String, (Option<String>, Option<String>, String)> = HashMap::new();
    store
        .read(|c| {
            let mut st = c.prepare("SELECT i.name,d.doc_type,d.correspondent,d.status FROM doc d JOIN item i ON i.id=d.item WHERE i.space=?1")?;
            let rows = st.query_map([sp.id], |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?, r.get::<_, Option<String>>(2)?, r.get::<_, String>(3)?)))?;
            for r in rows.flatten() {
                got.insert(r.0, (r.1.map(|t| t.to_lowercase()), r.2, r.3));
            }
            Ok(())
        })
        .map_err(|e| e.to_string())?;
    let after = tree_snapshot(dir);
    let mut ev = Eval {
        total: truth.len(),
        type_ok: 0,
        corr_ok: 0,
        review: 0,
        unread: 0,
        tree_changed: usize::from(before != after),
        per_type: Vec::new(),
    };
    let mut per: HashMap<String, (usize, usize)> = HashMap::new();
    for (name, ty, corr) in &truth {
        let e = per.entry(ty.clone()).or_default();
        e.0 += 1;
        if let Some((gt, gc, status)) = got.get(name) {
            if gt.as_deref() == Some(ty.as_str()) {
                ev.type_ok += 1;
                e.1 += 1;
            }
            if gc.as_deref().is_some_and(|c| c.eq_ignore_ascii_case(corr)) {
                ev.corr_ok += 1;
            }
            if status == "review" {
                ev.review += 1;
            }
            if matches!(
                status.as_str(),
                "unsupported" | "empty" | "needs_ocr" | "too_large" | "failed"
            ) {
                ev.unread += 1;
            }
        } else {
            ev.unread += 1;
        }
    }
    let mut pt: Vec<_> = per.into_iter().map(|(k, (n, ok))| (k, n, ok)).collect();
    pt.sort();
    ev.per_type = pt;
    Ok(ev)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_hundred_synthetic_documents_rules_only_and_nothing_moves() {
        let base = std::env::var_os("ERI_FILES_TEST_TMP")
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
            .join(format!("erif-corpus-{}", std::process::id()));
        let docs = base.join("docs");
        generate(&docs, 200, 42).unwrap();
        let cfg = crate::config::Config::from_source(&[("ERI_FILES_VOLUMES", "eval=/unused")][..])
            .unwrap();
        let ev = evaluate(
            &docs,
            &docs.join("labels.csv"),
            &base.join("work"),
            &cfg,
            true,
        )
        .unwrap();
        let (t, c) = (ev.type_ok as f64 / 200.0, ev.corr_ok as f64 / 200.0);
        eprintln!(
            "synthetic 200: type {t:.3} correspondent {c:.3} review {} per type {:?}",
            ev.review, ev.per_type
        );
        assert_eq!(ev.total, 201 - 1);
        assert_eq!(ev.tree_changed, 0, "no file moved, renamed or rewritten");
        assert!(
            t >= 0.85 && c >= 0.85,
            "rules-only on the synthetic corpus: type {t}, correspondent {c}"
        );
        std::fs::remove_dir_all(&base).ok();
    }
}
