// SPDX-License-Identifier: MPL-2.0
//! The compatibility namespace of the WebDAV bridge: `/remote.php/dav/files/<alias>/...`.
//!
//! The existing ingest walks that root and keys its documents on the hrefs it gets back, so the hrefs
//! have to stay what they are. Two things sit between an href and a space:
//!
//! * an **alias** per person (the name that appears in today's hrefs) that points at that person's
//!   home space;
//! * **mounts**: a folder of one namespace that is really a folder of another space. It is how a share
//!   keeps living at the recipient's path (`<recipient>/<share target>/...`) while the bytes stay in
//!   the owner's space. Without it every document under a share would look deleted to the ingest.
//!
//! The mapping is private configuration (names of people), read from a JSON file at start-up.

use std::collections::HashMap;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Mount {
    pub alias: String,
    /// Where it appears, below the alias root.
    pub at: Vec<String>,
    pub space: String,
    /// The folder of `space` it shows.
    pub to: Vec<String>,
    pub readonly: bool,
}

#[derive(Clone, Debug, Default)]
pub struct Compat {
    /// alias -> home space name
    pub aliases: HashMap<String, String>,
    pub mounts: Vec<Mount>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Resolved {
    /// `/` itself: the list of aliases.
    Root,
    /// A path inside a space. `auth_space` is the space whose scope grants the access (the alias home).
    Space {
        space: String,
        rel: Vec<String>,
        auth_space: String,
        readonly: bool,
    },
}

impl Compat {
    /// Parse the JSON file: `{"aliases":{"alice":"personal-alice"},"mounts":[{"alias":"bob","at":"Shared/x",
    /// "space":"personal-alice","to":"Projects/x","readonly":true}]}`.
    pub fn from_json(text: &str) -> Result<Compat, String> {
        let v: serde_json::Value =
            serde_json::from_str(text).map_err(|e| format!("compat file: {e}"))?;
        let mut c = Compat::default();
        if let Some(a) = v.get("aliases").and_then(|a| a.as_object()) {
            for (k, s) in a {
                c.aliases.insert(
                    k.clone(),
                    s.as_str()
                        .ok_or("alias target must be a string")?
                        .to_owned(),
                );
            }
        }
        let split = |s: &str| -> Vec<String> {
            s.split('/')
                .filter(|x| !x.is_empty())
                .map(str::to_owned)
                .collect()
        };
        for m in v
            .get("mounts")
            .and_then(|m| m.as_array())
            .into_iter()
            .flatten()
        {
            let g = |k: &str| {
                m.get(k)
                    .and_then(|x| x.as_str())
                    .ok_or(format!("mount needs `{k}`"))
            };
            c.mounts.push(Mount {
                alias: g("alias")?.to_owned(),
                at: split(g("at")?),
                space: g("space")?.to_owned(),
                to: split(m.get("to").and_then(|x| x.as_str()).unwrap_or("")),
                readonly: m
                    .get("readonly")
                    .and_then(serde_json::Value::as_bool)
                    .unwrap_or(false),
            });
        }
        // longest `at` first, so the most specific mount wins
        c.mounts.sort_by_key(|m| std::cmp::Reverse(m.at.len()));
        Ok(c)
    }

    /// Resolve the components of a DAV path (after the `/remote.php/dav/files` prefix).
    pub fn resolve(&self, comps: &[String]) -> Option<Resolved> {
        let Some((alias, rest)) = comps.split_first() else {
            return Some(Resolved::Root);
        };
        let home = self.aliases.get(alias)?;
        for m in self.mounts.iter().filter(|m| &m.alias == alias) {
            if rest.len() >= m.at.len() && rest[..m.at.len()] == m.at[..] {
                let mut rel = m.to.clone();
                rel.extend_from_slice(&rest[m.at.len()..]);
                return Some(Resolved::Space {
                    space: m.space.clone(),
                    rel,
                    auth_space: home.clone(),
                    readonly: m.readonly,
                });
            }
        }
        Some(Resolved::Space {
            space: home.clone(),
            rel: rest.to_vec(),
            auth_space: home.clone(),
            readonly: false,
        })
    }

    /// A folder that exists only because a mount sits below it (`Shared` for a mount at `Shared/x`).
    pub fn is_virtual_dir(&self, alias: &str, dir: &[String]) -> bool {
        self.mounts
            .iter()
            .any(|m| m.alias == alias && m.at.len() > dir.len() && m.at[..dir.len()] == dir[..])
    }

    /// What the mounts add to the listing of `dir`: (name, the mount when it is the leaf, `None` for an
    /// intermediate virtual folder).
    pub fn mount_entries(&self, alias: &str, dir: &[String]) -> Vec<(String, Option<&Mount>)> {
        let mut out: Vec<(String, Option<&Mount>)> = Vec::new();
        for m in self
            .mounts
            .iter()
            .filter(|m| m.alias == alias && m.at.len() > dir.len() && m.at[..dir.len()] == dir[..])
        {
            let name = m.at[dir.len()].clone();
            let leaf = (m.at.len() == dir.len() + 1).then_some(m);
            match out.iter_mut().find(|(n, _)| *n == name) {
                Some(e) => {
                    if e.1.is_none() {
                        e.1 = leaf;
                    }
                }
                None => out.push((name, leaf)),
            }
        }
        out
    }

    /// Mount points that appear directly inside the folder `dir` (below the alias root) of `alias`.
    pub fn mounts_in(&self, alias: &str, dir: &[String]) -> Vec<&Mount> {
        self.mounts
            .iter()
            .filter(|m| {
                m.alias == alias && m.at.len() == dir.len() + 1 && m.at[..dir.len()] == dir[..]
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| (*s).to_owned()).collect()
    }

    #[test]
    fn aliases_and_mounts_resolve_to_the_owner_space() {
        let cfg = Compat::from_json(
            r#"{"aliases":{"alice":"personal-alice","bob":"personal-bob"},
                "mounts":[{"alias":"bob","at":"Shared","space":"personal-alice","to":"Projects/Shared","readonly":true},
                          {"alias":"bob","at":"Shared/deep/er","space":"family","to":""}]}"#,
        )
        .unwrap();
        assert_eq!(cfg.resolve(&[]), Some(Resolved::Root));
        assert_eq!(cfg.resolve(&c(&["nobody"])), None);
        assert_eq!(
            cfg.resolve(&c(&["alice", "Docs", "a.pdf"])),
            Some(Resolved::Space {
                space: "personal-alice".into(),
                rel: c(&["Docs", "a.pdf"]),
                auth_space: "personal-alice".into(),
                readonly: false
            })
        );
        assert_eq!(
            cfg.resolve(&c(&["bob", "Shared", "x", "y.txt"])),
            Some(Resolved::Space {
                space: "personal-alice".into(),
                rel: c(&["Projects", "Shared", "x", "y.txt"]),
                auth_space: "personal-bob".into(),
                readonly: true
            })
        );
        // the most specific mount wins, and the mount root maps to the target folder itself
        assert_eq!(
            cfg.resolve(&c(&["bob", "Shared", "deep", "er"])),
            Some(Resolved::Space {
                space: "family".into(),
                rel: vec![],
                auth_space: "personal-bob".into(),
                readonly: false
            })
        );
        assert_eq!(cfg.mounts_in("bob", &[]).len(), 1);
        assert_eq!(cfg.mounts_in("bob", &c(&["Shared", "deep"])).len(), 1);
        assert_eq!(cfg.mounts_in("alice", &[]).len(), 0);
        // a mount below a folder that does not exist in the home tree makes that folder virtual
        assert!(
            cfg.is_virtual_dir("bob", &c(&["Shared"]))
                && cfg.is_virtual_dir("bob", &c(&["Shared", "deep"]))
        );
        assert!(
            !cfg.is_virtual_dir("bob", &c(&["Shared", "deep", "er"]))
                && !cfg.is_virtual_dir("alice", &c(&["Shared"]))
        );
        let e = cfg.mount_entries("bob", &c(&["Shared"]));
        assert_eq!(e.len(), 1);
        assert_eq!(e[0].0, "deep");
        assert!(e[0].1.is_none());
    }
}
