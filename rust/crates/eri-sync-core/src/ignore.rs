// SPDX-License-Identifier: MPL-2.0
//! Ignore rules: names the client never uploads, never downloads and never deletes (a browser's partial download, an
//! editor's lock file, a system's folder metadata).
//!
//! * A pattern is a glob over ONE path component (`*` any run, `?` any one character), compared without regard to case:
//!   `*.crdownload` ignores `a.crdownload` and `A.CRDOWNLOAD` and everything inside a folder of that name.
//! * A pattern with a `/` is anchored at the root of the synced folder and compared with the whole relative path (`*` and `?`
//!   never cross a `/`): `Installers/*.tmp`.
//! * The rules are data (the folder's configuration), not a hard-coded set: browsers add extensions.
//! * The engine's own names (`.eri-part`, the state folder, `.eri-swap-*`) are NOT part of this list: they are fixed in
//!   [`crate::names::is_hidden`] and the planner, so an edited list can never un-hide them.
//! * A rule list of its own is empty by default ([`IgnoreRules::default`]); the defaults a person wants for a Downloads
//!   folder are [`DEFAULT_IGNORE`], applied by the client's configuration.

use crate::names::{base_name, parent_of};

/// What a Downloads-style folder never syncs by default: partial downloads of the common browsers, temporary and lock files of
/// editors and office suites, the system's folder metadata, and the hidden names the Android media layer gives to a file that
/// is being written or trashed.
pub const DEFAULT_IGNORE: &[&str] = &[
    "*.crdownload",
    "*.part",
    "*.partial",
    "*.tmp",
    "*.temp",
    "*.download",
    "*.opdownload",
    "~$*",
    ".~lock.*#",
    ".DS_Store",
    ".localized",
    "Thumbs.db",
    "desktop.ini",
    ".pending-*",
    ".trashed-*",
];

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct IgnoreRules {
    /// Lower-cased patterns that match one component.
    names: Vec<Vec<char>>,
    /// Lower-cased patterns with a `/` (anchored, whole path).
    paths: Vec<Vec<char>>,
}

impl IgnoreRules {
    pub fn new<S: AsRef<str>>(patterns: &[S]) -> IgnoreRules {
        let mut r = IgnoreRules::default();
        for p in patterns {
            let p = p.as_ref().trim();
            if p.is_empty() || p.starts_with('#') {
                continue;
            }
            let anchored = p.starts_with('/');
            let p = p.trim_matches('/');
            if p.is_empty() {
                continue;
            }
            let chars: Vec<char> = p.to_lowercase().chars().collect();
            if anchored || p.contains('/') {
                r.paths.push(chars);
            } else {
                r.names.push(chars);
            }
        }
        r
    }

    /// The rules of [`DEFAULT_IGNORE`].
    pub fn defaults() -> IgnoreRules {
        IgnoreRules::new(DEFAULT_IGNORE)
    }

    pub fn is_empty(&self) -> bool {
        self.names.is_empty() && self.paths.is_empty()
    }

    /// The path (relative, `/`-separated) is ignored: it, or a folder above it, matches a rule.
    pub fn matches(&self, path: &str) -> bool {
        if self.is_empty() {
            return false;
        }
        let mut p = path;
        loop {
            if self.matches_one(p) {
                return true;
            }
            let up = parent_of(p);
            if up.is_empty() {
                return false;
            }
            p = up;
        }
    }

    /// This path itself (not what is above it).
    fn matches_one(&self, path: &str) -> bool {
        if !self.names.is_empty() {
            let name: Vec<char> = base_name(path).to_lowercase().chars().collect();
            if self.names.iter().any(|p| glob(p, &name, false)) {
                return true;
            }
        }
        if !self.paths.is_empty() {
            let whole: Vec<char> = path.to_lowercase().chars().collect();
            if self.paths.iter().any(|p| glob(p, &whole, true)) {
                return true;
            }
        }
        false
    }
}

/// `*` (any run), `?` (any one character); when `stop_at_slash`, neither crosses a `/`.
fn glob(p: &[char], s: &[char], stop_at_slash: bool) -> bool {
    let (mut pi, mut si) = (0usize, 0usize);
    let mut back: Option<(usize, usize)> = None;
    while si < s.len() {
        if pi < p.len() && p[pi] == '*' {
            back = Some((pi, si));
            pi += 1;
        } else if pi < p.len()
            && (p[pi] == s[si] || (p[pi] == '?' && !(stop_at_slash && s[si] == '/')))
        {
            pi += 1;
            si += 1;
        } else if let Some((bp, bs)) = back {
            if stop_at_slash && s[bs] == '/' {
                return false;
            }
            back = Some((bp, bs + 1));
            pi = bp + 1;
            si = bs + 1;
        } else {
            return false;
        }
    }
    while pi < p.len() && p[pi] == '*' {
        pi += 1;
    }
    pi == p.len()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_defaults_catch_partial_downloads_and_system_files_in_any_case() {
        let r = IgnoreRules::defaults();
        for p in [
            "movie.mkv.crdownload",
            "Docs/report.PDF.PART",
            "a/b/.DS_Store",
            "~$budget.xlsx",
            ".~lock.letter.odt#",
            "x.tmp",
            "Thumbs.db",
            ".pending-1700000000-photo.jpg",
            "setup.exe.opdownload",
        ] {
            assert!(r.matches(p), "{p} should be ignored");
        }
        for p in [
            "report.pdf",
            "notes.txt",
            "partial-results.csv",
            "download.pdf",
            "a/b/c.jpg",
            ".eri-swap-1",
        ] {
            assert!(!r.matches(p), "{p} must not be ignored");
        }
    }

    #[test]
    fn a_folder_that_matches_hides_everything_inside() {
        let r = IgnoreRules::defaults();
        assert!(r.matches("Safari file.download/Info.plist"));
        assert!(r.matches("Safari file.download"));
        assert!(!r.matches("downloads/file.pdf"));
    }

    #[test]
    fn question_mark_and_star_and_empty_rules() {
        let r = IgnoreRules::new(&["a?c", "x*y*z"]);
        assert!(r.matches("abc") && r.matches("sub/aXc") && !r.matches("ac") && !r.matches("abbc"));
        assert!(r.matches("xAAyBBz") && r.matches("xyz") && !r.matches("xyzz!"));
        assert!(!IgnoreRules::default().matches("anything.tmp"));
        assert!(IgnoreRules::new::<&str>(&[]).is_empty());
        assert!(IgnoreRules::new(&["", "# a comment", "/"]).is_empty());
    }

    #[test]
    fn a_pattern_with_a_slash_is_anchored_and_does_not_cross_folders() {
        let r = IgnoreRules::new(&["Installers/*.tmp", "/cache"]);
        assert!(r.matches("installers/a.tmp"));
        assert!(!r.matches("other/Installers/a.tmp"));
        assert!(!r.matches("Installers/deep/a.tmp"));
        assert!(r.matches("cache") && r.matches("cache/x/y"));
        assert!(!r.matches("x/cache"));
    }
}
