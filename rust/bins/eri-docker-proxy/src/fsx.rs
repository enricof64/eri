// SPDX-License-Identifier: MPL-2.0
//! `os.path.realpath` (non-strict) and `os.path.isdir`, as CPython 3.14 does them.
//!
//! The bind-mount rule is "the source must equal its realpath": no symlink
//! anywhere on the path. `std::fs::canonicalize` fails on a missing path,
//! where Python's non-strict realpath resolves what exists and appends the
//! rest; the rules need Python's answer (a missing directory is reported as
//! "not an existing directory", a symlink as "not canonical"). This is a port
//! of `posixpath.realpath(strict=False)`.

use std::collections::HashMap;

/// `os.path.realpath(path)` (strict=False).
pub fn realpath(filename: &str) -> String {
    let mut rest: Vec<Option<String>> = filename
        .split('/')
        .rev()
        .map(|s| Some(s.to_string()))
        .collect();
    let mut part_count = rest.len();
    let mut path = if filename.starts_with('/') {
        "/".to_string()
    } else {
        std::env::current_dir()
            .map(|p| p.to_string_lossy().into_owned())
            .unwrap_or_else(|_| "/".into())
    };
    let mut seen: HashMap<String, Option<String>> = HashMap::new();
    while part_count > 0 {
        let Some(item) = rest.pop() else { break };
        let Some(name) = item else {
            // a resolved symlink target: remember it for the link path below it
            if let Some(Some(link)) = rest.pop() {
                seen.insert(link, Some(path.clone()));
            }
            continue;
        };
        part_count -= 1;
        if name.is_empty() || name == "." {
            continue;
        }
        if name == ".." {
            path = match path.rfind('/') {
                Some(0) | None => "/".into(),
                Some(i) => path[..i].to_string(),
            };
            continue;
        }
        let newpath = if path == "/" {
            format!("/{name}")
        } else {
            format!("{path}/{name}")
        };
        let target = match std::fs::symlink_metadata(&newpath) {
            Err(_) => {
                path = newpath; // ignored error (missing, not a directory, no permission)
                continue;
            }
            Ok(m) if !m.file_type().is_symlink() => {
                path = newpath;
                continue;
            }
            Ok(_) => {
                if let Some(resolved) = seen.get(&newpath) {
                    match resolved {
                        Some(p) => path = p.clone(),
                        None => path = newpath, // a symlink loop: left unresolved
                    }
                    continue;
                }
                match std::fs::read_link(&newpath) {
                    Ok(t) => t.to_string_lossy().into_owned(),
                    Err(_) => {
                        path = newpath;
                        continue;
                    }
                }
            }
        };
        if target.starts_with('/') {
            path = "/".into();
        }
        seen.insert(newpath.clone(), None);
        rest.push(Some(newpath));
        rest.push(None);
        let parts: Vec<&str> = target.split('/').collect();
        part_count += parts.len();
        rest.extend(parts.into_iter().rev().map(|s| Some(s.to_string())));
    }
    path
}

/// `os.path.isdir(path)`: follows symlinks; any error is `false`.
pub fn isdir(path: &str) -> bool {
    !path.contains('\0') && std::fs::metadata(path).map(|m| m.is_dir()).unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn like_python() {
        let base = std::env::temp_dir().join(format!("eri-dp-fsx-{}", std::process::id()));
        let b = base.to_string_lossy().to_string();
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join("real/sub")).unwrap();
        std::fs::write(base.join("real/file"), "x").unwrap();
        symlink(base.join("real"), base.join("link")).unwrap();
        symlink("real/sub", base.join("rel")).unwrap();
        symlink(base.join("loop"), base.join("loop")).unwrap();
        let b = realpath(&b); // the temp dir itself may sit below a symlink
        assert_eq!(realpath(&format!("{b}/real/sub")), format!("{b}/real/sub"));
        assert_eq!(realpath(&format!("{b}/link/sub")), format!("{b}/real/sub"));
        assert_eq!(realpath(&format!("{b}/rel/x")), format!("{b}/real/sub/x"));
        assert_eq!(
            realpath(&format!("{b}/missing/x")),
            format!("{b}/missing/x")
        );
        assert_eq!(
            realpath(&format!("{b}/real/file/x")),
            format!("{b}/real/file/x")
        );
        assert_eq!(
            realpath(&format!("{b}//real/./sub/../sub")),
            format!("{b}/real/sub")
        );
        assert_eq!(realpath(&format!("{b}/loop")), format!("{b}/loop"));
        assert_eq!(realpath("/"), "/");
        assert_eq!(realpath("/.."), "/");
        assert!(
            isdir(&format!("{b}/link"))
                && !isdir(&format!("{b}/real/file"))
                && !isdir(&format!("{b}/loop"))
        );
        std::fs::remove_dir_all(&base).unwrap();
    }
}
