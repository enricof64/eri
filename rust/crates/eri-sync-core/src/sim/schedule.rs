// SPDX-License-Identifier: MPL-2.0
//! A recorded scenario: the concrete steps a seed produced (paths and bytes resolved, faults per sync round), in a text
//! form a regression test can embed. Replaying a schedule does not draw from the scenario's random stream, so a step can be
//! removed without the others changing: that is what the shrinker (`shrink.rs`) relies on.
//!
//! One step per line, fields separated by spaces, strings percent-escaped:
//!
//! ```text
//! header seed=7 clients=ci0nf0,ci1nf0
//! create 0 a v1-23
//! sync 0 6,8,12 crash=5 fseed=99
//! ```

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Step {
    Create {
        c: usize,
        path: String,
        data: Vec<u8>,
    },
    Edit {
        c: usize,
        path: String,
        data: Vec<u8>,
        safe: bool,
    },
    Delete {
        c: usize,
        path: String,
    },
    Rename {
        c: usize,
        from: String,
        to: String,
    },
    Mkdir {
        c: usize,
        path: String,
    },
    /// A plain write by a person that counts as created content (set-up of the disjoint scenario).
    Write {
        c: usize,
        path: String,
        data: Vec<u8>,
        safe: bool,
    },
    Sync {
        c: usize,
        net: (u32, u32, u32),
        crash: Option<u32>,
        fseed: u64,
    },
    SrvPut {
        path: String,
        data: Vec<u8>,
    },
    SrvDelete {
        path: String,
    },
    SrvMove {
        from: String,
        to: String,
    },
    SrvMkdir {
        path: String,
    },
    Compact,
    Rebuild {
        new_ids: bool,
    },
    DbLost {
        c: usize,
    },
    Revoke {
        c: usize,
        on: bool,
    },
    RootGone {
        c: usize,
    },
    Full {
        c: usize,
    },
    Unstable {
        c: usize,
        path: String,
    },
    /// During client `c`'s next sync round, just before its `at`-th call into the folder, the person renames `from` to `to`.
    Race {
        c: usize,
        at: u32,
        from: String,
        to: String,
    },
    /// The folder cannot read this entry any more (`why`: `permission`, `io`, `dataless`); with `after_scan`, only from the
    /// end of the client's next scan on (the permission taken away in the middle of a round).
    Unreadable {
        c: usize,
        path: String,
        why: String,
        after_scan: bool,
    },
    /// A person replaces the entry at `path` (whatever it was) by a symlink to somewhere outside the folder.
    Link {
        c: usize,
        path: String,
    },
    Heal,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Schedule {
    pub seed: u64,
    /// (case-folding volume, no file ids) per client
    pub clients: Vec<(bool, bool)>,
    pub steps: Vec<Step>,
    /// The disjoint scenario (I5) is checked for spurious conflict copies at the end.
    pub i5: bool,
}

impl Step {
    pub fn client(&self) -> Option<usize> {
        use Step::*;
        match self {
            Create { c, .. }
            | Edit { c, .. }
            | Delete { c, .. }
            | Rename { c, .. }
            | Mkdir { c, .. }
            | Write { c, .. }
            | Sync { c, .. }
            | DbLost { c }
            | Revoke { c, .. }
            | RootGone { c }
            | Full { c }
            | Unstable { c, .. }
            | Race { c, .. }
            | Unreadable { c, .. }
            | Link { c, .. } => Some(*c),
            _ => None,
        }
    }
    pub fn kind(&self) -> &'static str {
        use Step::*;
        match self {
            Create { .. } => "create",
            Edit { safe: true, .. } => "safe-save",
            Edit { .. } => "edit",
            Delete { .. } => "delete",
            Rename { .. } => "rename",
            Mkdir { .. } => "mkdir",
            Write { .. } => "write",
            Sync { .. } => "sync",
            SrvPut { .. } => "srv-put",
            SrvDelete { .. } => "srv-delete",
            SrvMove { .. } => "srv-move",
            SrvMkdir { .. } => "srv-mkdir",
            Compact => "compact",
            Rebuild { new_ids: true } => "rebuild-new-ids",
            Rebuild { .. } => "rebuild",
            DbLost { .. } => "db-lost",
            Revoke { on: true, .. } => "revoke",
            Revoke { .. } => "unrevoke",
            RootGone { .. } => "root-gone",
            Full { .. } => "disk-full",
            Unstable { .. } => "unstable",
            Race { .. } => "race",
            Unreadable { .. } => "unreadable",
            Link { .. } => "link",
            Heal => "heal",
        }
    }
    /// A step with the client index replaced.
    pub fn with_client(&self, to: usize) -> Step {
        use Step::*;
        let mut s = self.clone();
        match &mut s {
            Create { c, .. }
            | Edit { c, .. }
            | Delete { c, .. }
            | Rename { c, .. }
            | Mkdir { c, .. }
            | Write { c, .. }
            | Sync { c, .. }
            | DbLost { c }
            | Revoke { c, .. }
            | RootGone { c }
            | Full { c }
            | Unstable { c, .. }
            | Race { c, .. }
            | Unreadable { c, .. }
            | Link { c, .. } => *c = to,
            _ => {}
        }
        s
    }
}

fn esc(s: &[u8]) -> String {
    let mut o = String::new();
    for &b in s {
        if b.is_ascii_alphanumeric() || b"._-/()".contains(&b) {
            o.push(b as char);
        } else {
            o.push_str(&format!("%{b:02x}"));
        }
    }
    if o.is_empty() {
        o.push('%');
    }
    o
}

fn unesc(s: &str) -> Vec<u8> {
    if s == "%" {
        return vec![];
    }
    let b = s.as_bytes();
    let mut o = vec![];
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            let h = std::str::from_utf8(&b[i + 1..i + 3]).unwrap_or("00");
            o.push(u8::from_str_radix(h, 16).unwrap_or(0));
            i += 3;
        } else {
            o.push(b[i]);
            i += 1;
        }
    }
    o
}

impl Schedule {
    pub fn to_text(&self) -> String {
        use Step::*;
        let mut o = format!(
            "header seed={} i5={} clients={}\n",
            self.seed,
            self.i5 as u8,
            self.clients
                .iter()
                .map(|(a, b)| format!("ci{}nf{}", *a as u8, *b as u8))
                .collect::<Vec<_>>()
                .join(",")
        );
        for s in &self.steps {
            let l = match s {
                Create { c, path, data } => {
                    format!("create {c} {} {}", esc(path.as_bytes()), esc(data))
                }
                Edit {
                    c,
                    path,
                    data,
                    safe,
                } => {
                    format!(
                        "edit {c} {} {} {}",
                        esc(path.as_bytes()),
                        esc(data),
                        *safe as u8
                    )
                }
                Delete { c, path } => format!("delete {c} {}", esc(path.as_bytes())),
                Rename { c, from, to } => {
                    format!("rename {c} {} {}", esc(from.as_bytes()), esc(to.as_bytes()))
                }
                Mkdir { c, path } => format!("mkdir {c} {}", esc(path.as_bytes())),
                Write {
                    c,
                    path,
                    data,
                    safe,
                } => {
                    format!(
                        "write {c} {} {} {}",
                        esc(path.as_bytes()),
                        esc(data),
                        *safe as u8
                    )
                }
                Sync {
                    c,
                    net,
                    crash,
                    fseed,
                } => format!(
                    "sync {c} {},{},{} crash={} fseed={fseed:x}",
                    net.0,
                    net.1,
                    net.2,
                    crash.map_or("-".into(), |x| x.to_string())
                ),
                SrvPut { path, data } => format!("srv-put {} {}", esc(path.as_bytes()), esc(data)),
                SrvDelete { path } => format!("srv-delete {}", esc(path.as_bytes())),
                SrvMove { from, to } => {
                    format!("srv-move {} {}", esc(from.as_bytes()), esc(to.as_bytes()))
                }
                SrvMkdir { path } => format!("srv-mkdir {}", esc(path.as_bytes())),
                Compact => "compact".into(),
                Rebuild { new_ids } => format!("rebuild {}", *new_ids as u8),
                DbLost { c } => format!("db-lost {c}"),
                Revoke { c, on } => format!("revoke {c} {}", *on as u8),
                RootGone { c } => format!("root-gone {c}"),
                Full { c } => format!("disk-full {c}"),
                Unstable { c, path } => format!("unstable {c} {}", esc(path.as_bytes())),
                Race { c, at, from, to } => format!(
                    "race {c} {at} {} {}",
                    esc(from.as_bytes()),
                    esc(to.as_bytes())
                ),
                Unreadable {
                    c,
                    path,
                    why,
                    after_scan,
                } => format!(
                    "unreadable {c} {} {why} {}",
                    esc(path.as_bytes()),
                    *after_scan as u8
                ),
                Link { c, path } => format!("link {c} {}", esc(path.as_bytes())),
                Heal => "heal".into(),
            };
            o.push_str(&l);
            o.push('\n');
        }
        o
    }

    pub fn from_text(t: &str) -> Result<Schedule, String> {
        let mut sc = Schedule {
            seed: 0,
            clients: vec![],
            steps: vec![],
            i5: false,
        };
        let st = |x: &str| String::from_utf8_lossy(&unesc(x)).into_owned();
        for l in t
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
        {
            let f: Vec<&str> = l.split(' ').collect();
            let n = |i: usize| -> Result<usize, String> {
                f.get(i)
                    .and_then(|x| x.parse().ok())
                    .ok_or(format!("bad field {i} in `{l}`"))
            };
            let s = |i: usize| -> Result<String, String> {
                f.get(i)
                    .map(|x| st(x))
                    .ok_or(format!("missing field {i} in `{l}`"))
            };
            let d = |i: usize| -> Result<Vec<u8>, String> {
                f.get(i)
                    .map(|x| unesc(x))
                    .ok_or(format!("missing field {i} in `{l}`"))
            };
            use Step::*;
            let step = match f[0] {
                "header" => {
                    for kv in &f[1..] {
                        let (k, v) = kv.split_once('=').ok_or("bad header")?;
                        match k {
                            "seed" => sc.seed = v.parse().map_err(|_| "bad seed")?,
                            "i5" => sc.i5 = v == "1",
                            "clients" => {
                                sc.clients = v
                                    .split(',')
                                    .filter(|x| !x.is_empty())
                                    .map(|x| (x.contains("ci1"), x.contains("nf1")))
                                    .collect()
                            }
                            _ => {}
                        }
                    }
                    continue;
                }
                "create" => Create {
                    c: n(1)?,
                    path: s(2)?,
                    data: d(3)?,
                },
                "edit" => Edit {
                    c: n(1)?,
                    path: s(2)?,
                    data: d(3)?,
                    safe: n(4)? == 1,
                },
                "delete" => Delete {
                    c: n(1)?,
                    path: s(2)?,
                },
                "rename" => Rename {
                    c: n(1)?,
                    from: s(2)?,
                    to: s(3)?,
                },
                "mkdir" => Mkdir {
                    c: n(1)?,
                    path: s(2)?,
                },
                "write" => Write {
                    c: n(1)?,
                    path: s(2)?,
                    data: d(3)?,
                    safe: n(4)? == 1,
                },
                "sync" => {
                    let nf: Vec<u32> = f
                        .get(2)
                        .ok_or("sync net")?
                        .split(',')
                        .filter_map(|x| x.parse().ok())
                        .collect();
                    if nf.len() != 3 {
                        return Err(format!("bad net in `{l}`"));
                    }
                    let crash = f
                        .get(3)
                        .and_then(|x| x.strip_prefix("crash="))
                        .and_then(|x| x.parse().ok());
                    let fseed = f
                        .get(4)
                        .and_then(|x| x.strip_prefix("fseed="))
                        .and_then(|x| u64::from_str_radix(x, 16).ok())
                        .unwrap_or(0);
                    Sync {
                        c: n(1)?,
                        net: (nf[0], nf[1], nf[2]),
                        crash,
                        fseed,
                    }
                }
                "srv-put" => SrvPut {
                    path: s(1)?,
                    data: d(2)?,
                },
                "srv-delete" => SrvDelete { path: s(1)? },
                "srv-move" => SrvMove {
                    from: s(1)?,
                    to: s(2)?,
                },
                "srv-mkdir" => SrvMkdir { path: s(1)? },
                "compact" => Compact,
                "rebuild" => Rebuild {
                    new_ids: n(1)? == 1,
                },
                "db-lost" => DbLost { c: n(1)? },
                "revoke" => Revoke {
                    c: n(1)?,
                    on: n(2)? == 1,
                },
                "root-gone" => RootGone { c: n(1)? },
                "disk-full" => Full { c: n(1)? },
                "unstable" => Unstable {
                    c: n(1)?,
                    path: s(2)?,
                },
                "race" => Race {
                    c: n(1)?,
                    at: n(2)? as u32,
                    from: s(3)?,
                    to: s(4)?,
                },
                "unreadable" => Unreadable {
                    c: n(1)?,
                    path: s(2)?,
                    why: s(3)?,
                    after_scan: n(4)? == 1,
                },
                "link" => Link {
                    c: n(1)?,
                    path: s(2)?,
                },
                "heal" => Heal,
                other => return Err(format!("unknown step `{other}`")),
            };
            sc.steps.push(step);
        }
        Ok(sc)
    }
}
