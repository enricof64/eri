// SPDX-License-Identifier: MPL-2.0
//! JSON as CPython's `json` module reads and writes it.
//!
//! The policy inspects bodies the docker CLI sends and the Python proxy was
//! written against `json.loads`: it accepts `NaN`/`Infinity`, keeps integers
//! exact, and a duplicate key keeps its first position with the last value.
//! The rewrite of `GET /containers/json` re-serialises the `filters` object
//! with `json.dumps(…, separators=(",", ":"))` (ASCII only), and the deny
//! messages print values with Python's `repr`/`str`. All of that is here, so
//! the decisions and the bytes sent upstream match the Python proxy.
//!
//! Known, declared differences (DEVIATIONS.md): a lone surrogate (`"\ud800"`)
//! becomes U+FFFD; a body in UTF-16/UTF-32 or with UTF-8-encoded surrogates is
//! "not JSON"; nesting deeper than [`MAX_DEPTH`] is refused like a Python
//! RecursionError (the connection is closed).

use crate::py;

/// Deeper nesting is refused (Python raises RecursionError somewhere above
/// ~1000 levels; the server closes the connection either way).
pub const MAX_DEPTH: usize = 1000;

#[derive(Clone, Debug, PartialEq)]
pub enum Num {
    /// An integer literal: its value (saturated to i128) and its text.
    Int(i128, String),
    Float(f64),
}

#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Num(Num),
    Str(String),
    List(Vec<Value>),
    /// Insertion order of the first occurrence of each key, last value wins.
    Dict(Vec<(String, Value)>),
}

/// Why a document could not be read.
#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    /// Python raises ValueError (JSONDecodeError, UnicodeDecodeError).
    Invalid,
    /// Python raises RecursionError (not a ValueError: the caller closes the connection).
    TooDeep,
}

impl Value {
    pub fn get(&self, key: &str) -> Option<&Value> {
        match self {
            Value::Dict(items) => items.iter().find(|(k, _)| k == key).map(|(_, v)| v),
            _ => None,
        }
    }

    pub fn as_dict(&self) -> Option<&[(String, Value)]> {
        match self {
            Value::Dict(d) => Some(d),
            _ => None,
        }
    }

    pub fn as_list(&self) -> Option<&[Value]> {
        match self {
            Value::List(l) => Some(l),
            _ => None,
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(s) => Some(s),
            _ => None,
        }
    }

    /// Python truthiness.
    pub fn truthy(&self) -> bool {
        match self {
            Value::Null => false,
            Value::Bool(b) => *b,
            Value::Num(Num::Int(i, _)) => *i != 0,
            Value::Num(Num::Float(f)) => *f != 0.0, // NaN is true, like Python
            Value::Str(s) => !s.is_empty(),
            Value::List(l) => !l.is_empty(),
            Value::Dict(d) => !d.is_empty(),
        }
    }

    /// `v == 0` in Python (False, 0, 0.0 and -0.0).
    pub fn eq_zero(&self) -> bool {
        matches!(self, Value::Bool(false) | Value::Num(Num::Int(0, _)))
            || matches!(self, Value::Num(Num::Float(f)) if *f == 0.0)
    }

    /// `isinstance(v, int)`: an integer or a bool (bool is an int in Python).
    pub fn py_int(&self) -> Option<i128> {
        match self {
            Value::Bool(b) => Some(i128::from(*b)),
            Value::Num(Num::Int(i, _)) => Some(*i),
            _ => None,
        }
    }

    /// An integer that is not a bool (`_int` in rules.py).
    pub fn strict_int(&self) -> Option<i128> {
        match self {
            Value::Num(Num::Int(i, _)) => Some(*i),
            _ => None,
        }
    }

    /// `v == text` in Python.
    pub fn is_str(&self, text: &str) -> bool {
        matches!(self, Value::Str(s) if s == text)
    }

    /// Hashable in Python (usable as a dict key or in `x in dict`).
    pub fn hashable(&self) -> bool {
        !matches!(self, Value::List(_) | Value::Dict(_))
    }

    /// `str(v)`.
    pub fn py_str(&self) -> String {
        match self {
            Value::Str(s) => s.clone(),
            other => other.py_repr(),
        }
    }

    /// `repr(v)`.
    pub fn py_repr(&self) -> String {
        match self {
            Value::Null => "None".into(),
            Value::Bool(true) => "True".into(),
            Value::Bool(false) => "False".into(),
            Value::Num(Num::Int(_, text)) => int_text(text),
            Value::Num(Num::Float(f)) => py::repr_float(*f),
            Value::Str(s) => py::repr_str(s),
            Value::List(l) => format!(
                "[{}]",
                l.iter().map(Value::py_repr).collect::<Vec<_>>().join(", ")
            ),
            Value::Dict(d) => format!(
                "{{{}}}",
                d.iter()
                    .map(|(k, v)| format!("{}: {}", py::repr_str(k), v.py_repr()))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        }
    }
}

/// The decimal text of a JSON integer literal as Python prints the int ("-0" is 0).
fn int_text(text: &str) -> String {
    if text.trim_start_matches('-').bytes().all(|b| b == b'0') {
        "0".into()
    } else {
        text.to_string()
    }
}

/// `json.loads(data)` for bytes: UTF-8, an optional UTF-8 BOM.
pub fn loads_bytes(data: &[u8]) -> Result<Value, Error> {
    let data = data.strip_prefix(b"\xef\xbb\xbf").unwrap_or(data);
    let text = std::str::from_utf8(data).map_err(|_| Error::Invalid)?;
    loads(text)
}

/// `json.loads(text)` for a `str`.
pub fn loads(text: &str) -> Result<Value, Error> {
    let mut p = Parser {
        s: text.as_bytes(),
        i: 0,
        text,
    };
    p.ws();
    let v = p.value(0)?;
    p.ws();
    if p.i != p.s.len() {
        return Err(Error::Invalid); // "Extra data"
    }
    Ok(v)
}

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
    text: &'a str,
}

impl Parser<'_> {
    fn ws(&mut self) {
        while let Some(b' ' | b'\t' | b'\n' | b'\r') = self.s.get(self.i) {
            self.i += 1;
        }
    }

    fn eat(&mut self, lit: &str) -> bool {
        if self.s[self.i..].starts_with(lit.as_bytes()) {
            self.i += lit.len();
            true
        } else {
            false
        }
    }

    fn value(&mut self, depth: usize) -> Result<Value, Error> {
        if depth > MAX_DEPTH {
            return Err(Error::TooDeep);
        }
        match self.s.get(self.i) {
            Some(b'{') => self.object(depth),
            Some(b'[') => self.array(depth),
            Some(b'"') => self.string().map(Value::Str),
            Some(b'n') if self.eat("null") => Ok(Value::Null),
            Some(b't') if self.eat("true") => Ok(Value::Bool(true)),
            Some(b'f') if self.eat("false") => Ok(Value::Bool(false)),
            Some(b'N') if self.eat("NaN") => Ok(Value::Num(Num::Float(f64::NAN))),
            Some(b'I') if self.eat("Infinity") => Ok(Value::Num(Num::Float(f64::INFINITY))),
            Some(b'-') if self.s[self.i..].starts_with(b"-Infinity") => {
                self.i += 9;
                Ok(Value::Num(Num::Float(f64::NEG_INFINITY)))
            }
            Some(b'-' | b'0'..=b'9') => self.number(),
            _ => Err(Error::Invalid),
        }
    }

    fn object(&mut self, depth: usize) -> Result<Value, Error> {
        self.i += 1;
        let mut items: Vec<(String, Value)> = Vec::new();
        self.ws();
        if self.s.get(self.i) == Some(&b'}') {
            self.i += 1;
            return Ok(Value::Dict(items));
        }
        loop {
            self.ws();
            if self.s.get(self.i) != Some(&b'"') {
                return Err(Error::Invalid);
            }
            let k = self.string()?;
            self.ws();
            if self.s.get(self.i) != Some(&b':') {
                return Err(Error::Invalid);
            }
            self.i += 1;
            self.ws();
            let v = self.value(depth + 1)?;
            match items.iter_mut().find(|(ik, _)| *ik == k) {
                Some(slot) => slot.1 = v,
                None => items.push((k, v)),
            }
            self.ws();
            match self.s.get(self.i) {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(Value::Dict(items));
                }
                _ => return Err(Error::Invalid),
            }
        }
    }

    fn array(&mut self, depth: usize) -> Result<Value, Error> {
        self.i += 1;
        let mut items = Vec::new();
        self.ws();
        if self.s.get(self.i) == Some(&b']') {
            self.i += 1;
            return Ok(Value::List(items));
        }
        loop {
            self.ws();
            items.push(self.value(depth + 1)?);
            self.ws();
            match self.s.get(self.i) {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(Value::List(items));
                }
                _ => return Err(Error::Invalid),
            }
        }
    }

    fn number(&mut self) -> Result<Value, Error> {
        // -?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?  (ASCII digits only)
        let start = self.i;
        let digits = |p: &mut Self| {
            let s = p.i;
            while p.s.get(p.i).is_some_and(u8::is_ascii_digit) {
                p.i += 1;
            }
            p.i - s
        };
        if self.s.get(self.i) == Some(&b'-') {
            self.i += 1;
        }
        match self.s.get(self.i) {
            Some(b'0') => self.i += 1,
            Some(b'1'..=b'9') => {
                digits(self);
            }
            _ => return Err(Error::Invalid),
        }
        let mut float = false;
        if self.s.get(self.i) == Some(&b'.')
            && self.s.get(self.i + 1).is_some_and(u8::is_ascii_digit)
        {
            self.i += 1;
            digits(self);
            float = true;
        }
        if let Some(b'e' | b'E') = self.s.get(self.i) {
            let save = self.i;
            self.i += 1;
            if let Some(b'+' | b'-') = self.s.get(self.i) {
                self.i += 1;
            }
            if digits(self) == 0 {
                self.i = save; // not an exponent: "Extra data" follows
            } else {
                float = true;
            }
        }
        let text = &self.text[start..self.i];
        if float {
            Ok(Value::Num(Num::Float(
                text.parse().map_err(|_| Error::Invalid)?,
            )))
        } else {
            let v = text.parse::<i128>().unwrap_or(if text.starts_with('-') {
                i128::MIN
            } else {
                i128::MAX
            });
            Ok(Value::Num(Num::Int(v, text.to_string())))
        }
    }

    fn hex4(&mut self) -> Result<u32, Error> {
        let h = self.s.get(self.i..self.i + 4).ok_or(Error::Invalid)?;
        let h = std::str::from_utf8(h).map_err(|_| Error::Invalid)?;
        if !h.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(Error::Invalid);
        }
        self.i += 4;
        u32::from_str_radix(h, 16).map_err(|_| Error::Invalid)
    }

    fn string(&mut self) -> Result<String, Error> {
        self.i += 1; // opening quote
        let mut out = String::new();
        loop {
            let start = self.i;
            while let Some(&b) = self.s.get(self.i) {
                if b == b'"' || b == b'\\' || b < 0x20 {
                    break;
                }
                self.i += 1;
            }
            out.push_str(&self.text[start..self.i]);
            match self.s.get(self.i) {
                Some(b'"') => {
                    self.i += 1;
                    return Ok(out);
                }
                Some(b'\\') => {
                    self.i += 1;
                    let e = *self.s.get(self.i).ok_or(Error::Invalid)?;
                    self.i += 1;
                    match e {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let u = self.hex4()?;
                            let c = if (0xd800..0xdc00).contains(&u)
                                && self.s[self.i..].starts_with(b"\\u")
                            {
                                let save = self.i;
                                self.i += 2;
                                let lo = self.hex4()?;
                                if (0xdc00..0xe000).contains(&lo) {
                                    0x10000 + ((u - 0xd800) << 10) + (lo - 0xdc00)
                                } else {
                                    self.i = save; // the next escape stands alone
                                    u
                                }
                            } else {
                                u
                            };
                            out.push(char::from_u32(c).unwrap_or('\u{fffd}'));
                        }
                        _ => return Err(Error::Invalid),
                    }
                }
                _ => return Err(Error::Invalid), // control character or end of input
            }
        }
    }
}

/// `json.dumps(v, separators=(",", ":"))`: ASCII only (`ensure_ascii`).
pub fn dumps_compact(v: &Value) -> String {
    let mut out = String::new();
    dump(v, &mut out);
    out
}

fn dump(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Num(Num::Int(_, text)) => out.push_str(&int_text(text)),
        Value::Num(Num::Float(f)) => {
            if f.is_nan() {
                out.push_str("NaN")
            } else if f.is_infinite() {
                out.push_str(if *f > 0.0 { "Infinity" } else { "-Infinity" })
            } else {
                out.push_str(&py::repr_float(*f))
            }
        }
        Value::Str(s) => dump_str(s, out),
        Value::List(l) => {
            out.push('[');
            for (i, x) in l.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                dump(x, out);
            }
            out.push(']');
        }
        Value::Dict(d) => {
            out.push('{');
            for (i, (k, x)) in d.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                dump_str(k, out);
                out.push(':');
                dump(x, out);
            }
            out.push('}');
        }
    }
}

/// A JSON string as `json.dumps` writes it with `ensure_ascii=True`.
pub fn dump_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                let mut buf = [0u16; 2];
                for unit in c.encode_utf16(&mut buf) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &str) -> Value {
        Value::Str(v.into())
    }

    #[test]
    fn python_literals_and_numbers() {
        assert_eq!(loads("NaN").map(|v| v.truthy()), Ok(true));
        assert!(
            matches!(loads("-Infinity"), Ok(Value::Num(Num::Float(f))) if f == f64::NEG_INFINITY)
        );
        assert!(matches!(loads("1e400"), Ok(Value::Num(Num::Float(f))) if f.is_infinite()));
        let big = loads("123456789012345678901234567890123456789012").unwrap();
        assert_eq!(big.strict_int(), Some(i128::MAX));
        assert_eq!(big.py_repr(), "123456789012345678901234567890123456789012");
        assert_eq!(loads("-0").unwrap().py_repr(), "0");
        for bad in [
            "01",
            "1.",
            ".5",
            "1e",
            "-",
            "tru",
            "\"\\u12\"",
            "[1,]",
            "{\"a\":1,}",
            "\"a\tb\"",
            "\"\\x41\"",
            "{1:2}",
        ] {
            assert_eq!(loads(bad), Err(Error::Invalid), "{bad}");
        }
    }

    #[test]
    fn duplicate_keys_keep_the_first_position_and_the_last_value() {
        let v = loads(r#"{"a":1,"b":2,"a":3}"#).unwrap();
        assert_eq!(dumps_compact(&v), r#"{"a":3,"b":2}"#);
    }

    #[test]
    fn strings() {
        assert_eq!(loads(r#""\ud83d\ude00""#), Ok(s("\u{1f600}")));
        assert_eq!(loads(r#""\ud800x""#), Ok(s("\u{fffd}x")));
        assert_eq!(loads_bytes(b"\xef\xbb\xbf\"x\""), Ok(s("x")));
        assert_eq!(loads_bytes(b"\"\xff\""), Err(Error::Invalid));
    }

    #[test]
    fn depth() {
        assert!(
            loads(&format!(
                "{}{}",
                "[".repeat(MAX_DEPTH),
                "]".repeat(MAX_DEPTH)
            ))
            .is_ok()
        );
        let deep = format!("{}{}", "[".repeat(MAX_DEPTH + 2), "]".repeat(MAX_DEPTH + 2));
        assert_eq!(loads(&deep), Err(Error::TooDeep));
    }

    #[test]
    fn dumps_like_python() {
        let v = loads(r#"{"label":["é","\u00e9","😀"],"x":[1.5,1e400,-0,10,1E2,0.0001,1e-05,1e16,NaN,true,null]}"#).unwrap();
        assert_eq!(
            dumps_compact(&v),
            r#"{"label":["\u00e9","\u00e9","\ud83d\ude00"],"x":[1.5,Infinity,0,10,100.0,0.0001,1e-05,1e+16,NaN,true,null]}"#
        );
        assert_eq!(dumps_compact(&s("\u{7f}\u{1}")), r#""\u007f\u0001""#);
    }

    #[test]
    fn repr_and_str() {
        let v = loads(r#"["a",1,null,true,1.5,{"k":"v"}]"#).unwrap();
        assert_eq!(v.py_repr(), "['a', 1, None, True, 1.5, {'k': 'v'}]");
        assert_eq!(s("x").py_str(), "x");
        assert_eq!(Value::Null.py_str(), "None");
    }
}
