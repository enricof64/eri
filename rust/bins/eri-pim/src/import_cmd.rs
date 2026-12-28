// SPDX-License-Identifier: MPL-2.0
//! `eri-pim import ...`: the migration tooling's command line (docs/operate/pim-migration.md).
//!
//! ```text
//! eri-pim import run      --mapping M.json --bundle B.json [--bundle B2.json] [--apply] [--mode shadow|final] [--prune] [--report OUT.json]
//!                         [--window-days N|none] [--archive-dir DIR] [--create-missing]
//! eri-pim import verify   --mapping M.json --bundle B.json [--bundle B2.json]
//! eri-pim import rollback --source ID --run N
//! eri-pim import cutover  --source ID --area contacts|calendar [--reopen]
//! eri-pim import status   --source ID
//! ```
//!
//! * **Dry run by default**: `run` without `--apply` reads the target in one `READ ONLY` transaction and prints the report.
//! * **No new calendar by accident**: when the plan would create a calendar collection that does not exist yet (a typo in a
//!   mapped slug, an unmapped source calendar slugified by `owners`), `run` refuses, dry run included (exit 5, nothing written),
//!   unless `--create-missing` is given. Address books are not affected.
//! * **This command has no network.** It reads bundle FILES that `eri-import-fetch` wrote; nothing here can reach a source, and
//!   nothing can reach anybody else.
//! * Writing takes the single-writer lock, so it cannot run beside `eri-pim serve` (stop it, apply, start it again).
//! * Output lines are counts and codes: never a name, an address, a UID or a path of the source.

use crate::admin;
use eri_pim_import::bundle::{Bundle, FORMAT, Mapping};
use eri_pim_import::plan::{Options, Plan, build_plan, verify};
use eri_pim_store::Store;
use eri_pim_store::import::{AREAS, Mode, Op, Snapshot};

pub struct Output {
    pub lines: Vec<String>,
    pub code: u8,
}

fn args_of(args: &[String], name: &str) -> Vec<String> {
    args.iter()
        .enumerate()
        .filter(|(_, a)| *a == name)
        .filter_map(|(i, _)| args.get(i + 1).cloned())
        .collect()
}

fn flag(args: &[String], name: &str) -> bool {
    args.iter().any(|a| a == name)
}

fn read_inputs(args: &[String]) -> Result<(Mapping, Vec<Bundle>), String> {
    let mp = args_of(args, "--mapping")
        .pop()
        .ok_or("--mapping FILE is required")?;
    let map: Mapping = serde_json::from_slice(
        &std::fs::read(&mp).map_err(|_| "cannot read the mapping file".to_string())?,
    )
    .map_err(|_| "the mapping file is not valid".to_string())?;
    if map.scope.is_empty() || map.source_id.is_empty() {
        return Err("the mapping needs `scope` and `source_id`".into());
    }
    let mut bundles = vec![];
    for b in args_of(args, "--bundle") {
        let bundle: Bundle = serde_json::from_slice(
            &std::fs::read(&b).map_err(|_| "cannot read a bundle file".to_string())?,
        )
        .map_err(|_| "a bundle file is not valid".to_string())?;
        if bundle.format != FORMAT {
            return Err("a bundle has an unknown format".into());
        }
        bundles.push(bundle);
    }
    if bundles.is_empty() {
        return Err("--bundle FILE is required (one or more)".into());
    }
    Ok((map, bundles))
}

fn salt() -> String {
    uuid::Uuid::now_v7().simple().to_string()
}

/// Plan against the target as it is now: the collections the plan targets come first (they do not depend on the target).
async fn plan_now(
    store: &Store,
    bundles: &[Bundle],
    map: &Mapping,
    opt: &Options,
) -> Result<(Plan, Snapshot), String> {
    let first = build_plan(bundles, map, &Snapshot::default(), opt);
    let snap = store
        .import_snapshot(&map.source_id, &first.targets)
        .await
        .map_err(|e| e.to_string())?;
    Ok((build_plan(bundles, map, &snap, opt), snap))
}

/// How many calendar collections the plan would create (address books do not count).
fn new_calendars(p: &Plan) -> usize {
    p.ops
        .iter()
        .filter(|o| matches!(o, Op::EnsureCollection { c, .. } if !c.book))
        .count()
}

fn refuse_line(n: usize) -> String {
    format!(
        "REFUSED: the plan would create {n} new calendar collection(s); map them to an existing one or pass --create-missing"
    )
}

fn summary(p: &Plan) -> Vec<String> {
    let c = |k: &str| p.report.counts.get(k).copied().unwrap_or(0);
    let mut l = vec![format!(
        "plan {}: {} writes, {} reviews",
        &p.plan_hash[..12],
        p.ops.len(),
        p.reviews.len()
    )];
    for area in ["contacts", "calendar"] {
        if c(&format!("area.cut_over.{area}")) > 0 {
            l.push(format!(
                "  area {area} was cut over to the native service: nothing is planned for it"
            ));
        }
    }
    for kind in [
        "cards",
        "objects",
        "people",
        "notes",
        "interactions",
        "reminders",
        "tags",
    ] {
        let parts: Vec<String> = [
            "in",
            "created",
            "updated",
            "unchanged",
            "adopted",
            "changed_in_target",
            "deleted_in_target",
            "uid_taken_native",
            "removed",
            "missing_in_source",
        ]
        .iter()
        .filter_map(|s| {
            let v = c(&format!("{kind}.{s}"));
            (v > 0).then(|| format!("{s} {v}"))
        })
        .collect();
        if !parts.is_empty() {
            l.push(format!("  {kind}: {}", parts.join(", ")));
        }
    }
    l
}

pub async fn run(dsn: &str, args: &[String]) -> Result<Output, String> {
    let store = Store::new(
        admin::pool(dsn, 4)?,
        &eri_config::get_or(&eri_config::Env, "ERI_PIM_DEFAULT_CC", ""),
    );
    store
        .check_import_schema()
        .await
        .map_err(|e| e.to_string())?;
    let default_cc = eri_config::get_or(&eri_config::Env, "ERI_PIM_DEFAULT_CC", "");
    let sub = args.first().map(String::as_str);
    let rest = args.get(1..).unwrap_or(&[]);
    let mut out = Output {
        lines: vec![],
        code: 0,
    };
    match sub {
        Some("run") => {
            let (map, bundles) = read_inputs(rest)?;
            let apply = flag(rest, "--apply");
            let mode = match args_of(rest, "--mode").pop().as_deref() {
                None | Some("shadow") => Mode::Shadow,
                Some("final") => Mode::Final,
                _ => return Err("--mode is shadow or final".into()),
            };
            let window_days = window_of(rest)?;
            let opt = Options {
                prune: flag(rest, "--prune"),
                salt: salt(),
                default_cc,
                dry_run: !apply,
                window_days,
                now: now_rfc3339(),
            };
            let archive_dir = args_of(rest, "--archive-dir").pop();
            let create_missing = flag(rest, "--create-missing");
            if !apply {
                let (p, _) = plan_now(&store, &bundles, &map, &opt).await?;
                out.lines
                    .push("DRY RUN: nothing was written. Add --apply to write.".into());
                let n = new_calendars(&p);
                if n > 0 && !create_missing {
                    out.lines.push(refuse_line(n));
                    out.code = 5;
                }
                out.lines.extend(summary(&p));
                if let Some(path) = args_of(rest, "--report").pop() {
                    write_report(&path, &p)?;
                }
                return Ok(out);
            }
            // writing: the single-writer lock first (a running service holds it), then the plan again under the lock
            let _lock = admin::take_writer_lock(dsn).await?;
            let (p, _) = plan_now(&store, &bundles, &map, &opt).await?;
            let n = new_calendars(&p);
            if n > 0 && !create_missing {
                return Err(refuse_line(n));
            }
            if !p.archive.is_empty() {
                let dir = archive_dir.as_deref().ok_or("events outside the window need --archive-dir DIR (they are exported there as read-only files, never into the live calendar)")?;
                let n = write_archive(dir, &map.source_id, &p)?;
                out.lines
                    .push(format!("archive: {n} files written, read-only"));
            }
            let counts = serde_json::to_string(&p.report.counts)
                .map_err(|_| "cannot encode the counts".to_string())?;
            let st = store
                .import_apply(
                    &map.source_id,
                    mode,
                    &p.plan_hash,
                    &counts,
                    &p.ops,
                    &p.reviews,
                )
                .await
                .map_err(|e| e.to_string())?;
            out.lines.push(format!(
                "applied as run {} ({}): created {:?}, updated {:?}, removed {:?}",
                st.run_id,
                mode.as_str(),
                st.created,
                st.updated,
                st.removed
            ));
            out.lines.extend(summary(&p));
            // the check after the write: a fresh plan has nothing left to do and the target holds the source's bytes
            let (q, snap) = plan_now(
                &store,
                &bundles,
                &map,
                &Options {
                    dry_run: true,
                    ..opt
                },
            )
            .await?;
            let v = verify(&q, &snap);
            out.lines.push(format!(
                "verification: {}",
                if v.ok { "OK" } else { "NOT OK" }
            ));
            if !v.ok {
                out.code = 4;
            }
            if let Some(path) = args_of(rest, "--report").pop() {
                write_report(&path, &p)?;
            }
        }
        Some("verify") => {
            let (map, bundles) = read_inputs(rest)?;
            let (p, snap) = plan_now(
                &store,
                &bundles,
                &map,
                &Options {
                    salt: salt(),
                    default_cc,
                    dry_run: true,
                    prune: false,
                    window_days: window_of(rest)?,
                    now: now_rfc3339(),
                },
            )
            .await?;
            let v = verify(&p, &snap);
            out.lines
                .push(serde_json::to_string(&v).unwrap_or_default());
            if !v.ok {
                out.code = 4;
            }
        }
        Some("rollback") => {
            let source = args_of(rest, "--source")
                .pop()
                .ok_or("--source ID is required")?;
            let run: i64 = args_of(rest, "--run")
                .pop()
                .and_then(|r| r.parse().ok())
                .ok_or("--run N is required")?;
            let _lock = admin::take_writer_lock(dsn).await?;
            let u = store
                .import_rollback(&source, run)
                .await
                .map_err(|e| match e {
                    eri_pim_store::StoreError::Conflict => {
                        "only the LAST applied run of a source can be undone".to_string()
                    }
                    e => e.to_string(),
                })?;
            out.lines.push(format!("run {run} undone: {} records restored or removed, {} left alone because they changed after the import, {} people kept", u.undone, u.refused_changed, u.kept));
            if u.refused_changed + u.kept > 0 {
                out.code = 3;
            }
        }
        Some("cutover") => {
            let source = args_of(rest, "--source")
                .pop()
                .ok_or("--source ID is required")?;
            let area = args_of(rest, "--area")
                .pop()
                .ok_or("--area contacts|calendar is required")?;
            if !AREAS.contains(&area.as_str()) {
                return Err("--area is contacts or calendar".into());
            }
            let to = if flag(rest, "--reopen") {
                "external"
            } else {
                "pim"
            };
            let _lock = admin::take_writer_lock(dsn).await?;
            store
                .import_set_writer(&area, to, &source)
                .await
                .map_err(|e| e.to_string())?;
            out.lines.push(format!(
                "area {area}: the writer is now `{to}`{}",
                if to == "pim" {
                    " (the importer refuses this area)"
                } else {
                    " (the importer may write again)"
                }
            ));
        }
        Some("status") => {
            let source = args_of(rest, "--source")
                .pop()
                .ok_or("--source ID is required")?;
            for (k, n) in store
                .import_journal_counts(&source)
                .await
                .map_err(|e| e.to_string())?
            {
                out.lines.push(format!("journal {k}: {n}"));
            }
        }
        _ => return Err("usage: eri-pim import run|verify|rollback|cutover|status ...".into()),
    }
    Ok(out)
}

fn write_report(path: &str, p: &Plan) -> Result<(), String> {
    // counts and hashes only: safe to keep, still created 0600
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
        .map_err(|_| "cannot create the report file (it must not exist)".to_string())?;
    f.write_all(p.report.to_json().as_bytes())
        .map_err(|_| "cannot write the report".to_string())
}

fn window_of(rest: &[String]) -> Result<Option<i64>, String> {
    match args_of(rest, "--window-days").pop().as_deref() {
        None => Ok(Some(30)),
        Some("none") => Ok(None),
        Some(n) => Ok(Some(
            n.parse::<i64>()
                .map_err(|_| "--window-days is a number of days or `none`".to_string())?
                .max(0),
        )),
    }
}

fn now_rfc3339() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64);
    chrono::DateTime::from_timestamp(secs, 0)
        .map_or_else(String::new, |d| d.format("%Y-%m-%dT%H:%M:%SZ").to_string())
}

/// Old events as plain `.ics` files (names are a hash of the UID, mode 0400), outside the database and the live calendar.
pub fn write_archive(dir: &str, source: &str, p: &Plan) -> Result<usize, String> {
    use std::io::Write;
    use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
    let d = std::path::Path::new(dir).join(
        source
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '-')
            .collect::<String>(),
    );
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&d)
        .map_err(|_| "cannot create the archive folder".to_string())?;
    let mut n = 0;
    for (name, raw) in &p.archive {
        let path = d.join(name);
        if path.exists() {
            continue; // already archived by an earlier run: files are never rewritten
        }
        let mut f = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o400)
            .open(&path)
            .map_err(|_| "cannot write an archive file".to_string())?;
        f.write_all(raw.as_bytes())
            .map_err(|_| "cannot write an archive file".to_string())?;
        n += 1;
    }
    Ok(n)
}
