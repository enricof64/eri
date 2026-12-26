// SPDX-License-Identifier: MPL-2.0
//! Canonical JSON: the one byte string a value has. Same bytes as Python's
//! `json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()`.
//!
//! Written out by hand rather than taken from `serde_json::to_vec`, on purpose: the key order of
//! `serde_json::Map` depends on a cargo feature (`preserve_order`) that any crate in the workspace
//! can switch on, and the escaping rules are part of the contract, not of a serializer's defaults.

use serde_json::Value;

/// Containers nested deeper than this are refused (Python's `MAX_DEPTH`).
pub const MAX_DEPTH: usize = 16;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CanonError {
    /// A number that is not an integer: it has two spellings.
    Float,
    TooDeep,
}

impl std::fmt::Display for CanonError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            CanonError::Float => "a non-integer number is not canonical",
            CanonError::TooDeep => "nested too deep",
        })
    }
}

impl std::error::Error for CanonError {}

/// The canonical bytes of `v`.
pub fn canonical_bytes(v: &Value) -> Result<Vec<u8>, CanonError> {
    let mut out = Vec::with_capacity(256);
    write(v, 0, &mut out)?;
    Ok(out)
}

fn write(v: &Value, depth: usize, out: &mut Vec<u8>) -> Result<(), CanonError> {
    match v {
        Value::Null => out.extend_from_slice(b"null"),
        Value::Bool(true) => out.extend_from_slice(b"true"),
        Value::Bool(false) => out.extend_from_slice(b"false"),
        Value::Number(n) => {
            if n.is_f64() {
                return Err(CanonError::Float);
            }
            out.extend_from_slice(n.to_string().as_bytes());
        }
        Value::String(s) => write_str(s, out),
        Value::Array(a) => {
            if depth >= MAX_DEPTH {
                return Err(CanonError::TooDeep);
            }
            out.push(b'[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(b',');
                }
                write(x, depth + 1, out)?;
            }
            out.push(b']');
        }
        Value::Object(m) => {
            if depth >= MAX_DEPTH {
                return Err(CanonError::TooDeep);
            }
            // by code point: for UTF-8 that is byte order, the order of Python's `sorted(str)`
            let mut entries: Vec<(&String, &Value)> = m.iter().collect();
            entries.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));
            out.push(b'{');
            for (i, (k, x)) in entries.into_iter().enumerate() {
                if i > 0 {
                    out.push(b',');
                }
                write_str(k, out);
                out.push(b':');
                write(x, depth + 1, out)?;
            }
            out.push(b'}');
        }
    }
    Ok(())
}

/// Python's `ensure_ascii=False` escaping: `"` `\` and the C0 controls; everything else raw
/// (U+007F, U+2028 and U+2029 included).
fn write_str(s: &str, out: &mut Vec<u8>) {
    out.push(b'"');
    let mut buf = [0u8; 4];
    for c in s.chars() {
        match c {
            '"' => out.extend_from_slice(b"\\\""),
            '\\' => out.extend_from_slice(b"\\\\"),
            '\n' => out.extend_from_slice(b"\\n"),
            '\r' => out.extend_from_slice(b"\\r"),
            '\t' => out.extend_from_slice(b"\\t"),
            '\u{8}' => out.extend_from_slice(b"\\b"),
            '\u{c}' => out.extend_from_slice(b"\\f"),
            c if (c as u32) < 0x20 => {
                out.extend_from_slice(format!("\\u{:04x}", c as u32).as_bytes());
            }
            c => out.extend_from_slice(c.encode_utf8(&mut buf).as_bytes()),
        }
    }
    out.push(b'"');
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn text(v: &Value) -> String {
        String::from_utf8(canonical_bytes(v).unwrap()).unwrap()
    }

    #[test]
    fn keys_sort_by_code_point_not_by_utf16() {
        let v = json!({"\u{10000}": 1, "\u{ffff}": 2, "b": 3, "a": 4, "\u{e9}": 5});
        assert_eq!(
            text(&v),
            "{\"a\":4,\"b\":3,\"\u{e9}\":5,\"\u{ffff}\":2,\"\u{10000}\":1}"
        );
    }

    #[test]
    fn escapes_are_the_python_ones() {
        assert_eq!(
            text(&json!(
                "\"\\\n\r\t\u{8}\u{c}\u{0}\u{1f}\u{7f}\u{2028}\u{1f600}"
            )),
            "\"\\\"\\\\\\n\\r\\t\\b\\f\\u0000\\u001f\u{7f}\u{2028}\u{1f600}\""
        );
    }

    #[test]
    fn integers_pass_and_floats_do_not() {
        assert_eq!(
            text(&json!([0, -1, 18446744073709551615u64])),
            "[0,-1,18446744073709551615]"
        );
        assert_eq!(canonical_bytes(&json!(1.5)), Err(CanonError::Float));
        assert_eq!(
            canonical_bytes(&json!({"a": [1.0]})),
            Err(CanonError::Float)
        );
    }

    #[test]
    fn depth_is_limited_at_sixteen_containers() {
        let nest = |n: usize| (0..n).fold(json!(1), |v, _| json!({ "a": v }));
        assert!(canonical_bytes(&nest(MAX_DEPTH)).is_ok());
        assert_eq!(
            canonical_bytes(&nest(MAX_DEPTH + 1)),
            Err(CanonError::TooDeep)
        );
    }
}
