// SPDX-License-Identifier: MPL-2.0
//! Logs of the ERI Rust services: one JSON object per line on stdout.
//!
//! The rules (docs/dev/rust.md, "Logs"), the same as for the Python services:
//!
//! - messages are short English sentences; the facts go in fields;
//! - never a request or response body, a header value, a query string, a
//!   token, a user name, an e-mail address or a host path chosen by a user.
//!   Log the *kind* of thing instead: a route template (`/containers/{ref}/kill`),
//!   a reason code (`bind_outside_roots`), a status, a duration, a count;
//! - user-controlled text that must appear goes through [`clip`], which drops
//!   control characters and bounds the length.
//!
//! Services log with the `tracing` macros (re-exported here as [`tracing`]);
//! this crate is the subscriber. It is deliberately tiny (no spans, no
//! filtering by module, no dependency besides `tracing`) because it ships in
//! the most privileged images. A line looks like
//!
//! ```text
//! {"ts":"2026-12-19T21:03:04.123Z","level":"WARN","service":"eri-docker-proxy","msg":"request denied","status":403}
//! ```
//!
//! The level comes from `ERI_LOG_LEVEL` (`error`, `warn`, `info`, `debug`,
//! `trace`; default `info`).

use std::fmt::Write as _;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

pub use tracing;
use tracing::field::{Field, Visit};
use tracing::span::{Attributes, Id, Record};
use tracing::{Event, Level, Metadata, Subscriber};

/// The level named by `value` (`ERI_LOG_LEVEL`), `info` when unset or unknown.
pub fn level_from(value: Option<&str>) -> Level {
    match value.map(|v| v.trim().to_ascii_lowercase()).as_deref() {
        Some("error") => Level::ERROR,
        Some("warn" | "warning") => Level::WARN,
        Some("debug") => Level::DEBUG,
        Some("trace") => Level::TRACE,
        _ => Level::INFO,
    }
}

/// Install the JSON subscriber on stdout for `service`. Call once, first thing
/// in `main`; a second call keeps the first subscriber.
pub fn init(service: &'static str) {
    let level = level_from(std::env::var("ERI_LOG_LEVEL").ok().as_deref());
    let _ =
        tracing::subscriber::set_global_default(JsonLines::new(service, level, std::io::stdout()));
}

/// The subscriber: JSON lines written to `W`.
pub struct JsonLines<W: std::io::Write + Send> {
    service: &'static str,
    level: Level,
    out: Mutex<W>,
}

impl<W: std::io::Write + Send> JsonLines<W> {
    pub fn new(service: &'static str, level: Level, out: W) -> Self {
        Self {
            service,
            level,
            out: Mutex::new(out),
        }
    }

    /// The writer back (tests).
    pub fn into_inner(self) -> W {
        self.out.into_inner().unwrap_or_else(|e| e.into_inner())
    }

    fn line(&self, event: &Event<'_>) -> String {
        let mut v = Fields {
            msg: String::new(),
            rest: String::new(),
        };
        event.record(&mut v);
        let mut s = String::with_capacity(96 + v.msg.len() + v.rest.len());
        s.push_str("{\"ts\":\"");
        s.push_str(&rfc3339_millis(SystemTime::now()));
        s.push_str("\",\"level\":\"");
        s.push_str(event.metadata().level().as_str());
        s.push_str("\",\"service\":");
        push_json_str(&mut s, self.service);
        s.push_str(",\"msg\":");
        push_json_str(&mut s, &v.msg);
        s.push_str(&v.rest);
        s.push_str("}\n");
        s
    }
}

impl<W: std::io::Write + Send + 'static> Subscriber for JsonLines<W> {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        metadata.level() <= &self.level
    }
    fn max_level_hint(&self) -> Option<tracing::level_filters::LevelFilter> {
        Some(tracing::level_filters::LevelFilter::from_level(self.level))
    }
    fn new_span(&self, _: &Attributes<'_>) -> Id {
        Id::from_u64(1) // spans are not recorded
    }
    fn record(&self, _: &Id, _: &Record<'_>) {}
    fn record_follows_from(&self, _: &Id, _: &Id) {}
    fn event(&self, event: &Event<'_>) {
        let line = self.line(event);
        let mut out = self.out.lock().unwrap_or_else(|e| e.into_inner());
        // A full or closed stdout must not crash a service: the line is lost.
        let _ = out.write_all(line.as_bytes());
        let _ = out.flush();
    }
    fn enter(&self, _: &Id) {}
    fn exit(&self, _: &Id) {}
}

struct Fields {
    msg: String,
    rest: String,
}

impl Fields {
    fn key(&mut self, field: &Field) {
        self.rest.push(',');
        push_json_str(&mut self.rest, field.name());
        self.rest.push(':');
    }
}

impl Visit for Fields {
    fn record_str(&mut self, field: &Field, value: &str) {
        if field.name() == "message" {
            self.msg = value.to_string();
        } else {
            self.key(field);
            push_json_str(&mut self.rest, value);
        }
    }
    fn record_i64(&mut self, field: &Field, value: i64) {
        self.key(field);
        let _ = write!(self.rest, "{value}");
    }
    fn record_u64(&mut self, field: &Field, value: u64) {
        self.key(field);
        let _ = write!(self.rest, "{value}");
    }
    fn record_bool(&mut self, field: &Field, value: bool) {
        self.key(field);
        self.rest.push_str(if value { "true" } else { "false" });
    }
    fn record_f64(&mut self, field: &Field, value: f64) {
        self.key(field);
        if value.is_finite() {
            let _ = write!(self.rest, "{value}");
        } else {
            self.rest.push_str("null");
        }
    }
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        let text = format!("{value:?}");
        self.record_str(field, &text);
    }
}

/// Append `value` as a JSON string (quotes included).
pub fn push_json_str(out: &mut String, value: &str) {
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 || c == '\u{7f}' || c == '\u{2028}' || c == '\u{2029}' => {
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// `text` made safe for a log field: control characters become `?`, and at
/// most `max` characters are kept (an ellipsis marks the cut).
pub fn clip(text: &str, max: usize) -> String {
    let mut out: String = text
        .chars()
        .take(max)
        .map(|c| if c.is_control() { '?' } else { c })
        .collect();
    if text.chars().nth(max).is_some() {
        out.push('…');
    }
    out
}

/// `2026-12-19T21:03:04.123Z` (UTC, milliseconds).
pub fn rfc3339_millis(t: SystemTime) -> String {
    let d = t.duration_since(UNIX_EPOCH).unwrap_or_default();
    let secs = d.as_secs();
    let (days, rem) = ((secs / 86_400) as i64, secs % 86_400);
    // civil-from-days (H. Hinnant), proleptic Gregorian calendar
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{:03}Z",
        rem / 3_600,
        rem % 3_600 / 60,
        rem % 60,
        d.subsec_millis()
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use std::time::Duration;

    #[derive(Clone, Default)]
    struct Buf(Arc<Mutex<Vec<u8>>>);

    impl std::io::Write for Buf {
        fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(b);
            Ok(b.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    fn capture(level: Level, f: impl FnOnce()) -> String {
        let buf = Buf::default();
        let sub = JsonLines::new("eri-test", level, buf.clone());
        tracing::subscriber::with_default(sub, f);
        String::from_utf8(buf.0.lock().unwrap().clone()).unwrap()
    }

    #[test]
    fn one_json_object_per_line_with_service_and_fields() {
        let out = capture(Level::INFO, || {
            tracing::warn!(
                status = 403u16,
                route = "/containers/{ref}/kill",
                ok = false,
                "request denied"
            );
            tracing::debug!("not shown at info");
        });
        let lines: Vec<&str> = out.lines().collect();
        assert_eq!(lines.len(), 1, "{out}");
        let l = lines[0];
        assert!(l.starts_with("{\"ts\":\"") && l.ends_with('}'), "{l}");
        assert!(
            l.contains("\"level\":\"WARN\",\"service\":\"eri-test\",\"msg\":\"request denied\""),
            "{l}"
        );
        assert!(
            l.contains(",\"status\":403,\"route\":\"/containers/{ref}/kill\",\"ok\":false}"),
            "{l}"
        );
    }

    #[test]
    fn strings_are_escaped() {
        let out = capture(Level::TRACE, || {
            tracing::info!(reason = "a\"b\\c\nd\u{1}", "x")
        });
        assert!(out.contains(r#""reason":"a\"b\\c\nd\u0001""#), "{out}");
        assert_eq!(out.lines().count(), 1);
    }

    #[test]
    fn levels() {
        assert_eq!(level_from(None), Level::INFO);
        assert_eq!(level_from(Some(" DEBUG ")), Level::DEBUG);
        assert_eq!(level_from(Some("warning")), Level::WARN);
        assert_eq!(level_from(Some("nonsense")), Level::INFO);
        let out = capture(Level::ERROR, || tracing::warn!("hidden"));
        assert!(out.is_empty());
    }

    #[test]
    fn clip_bounds_and_cleans() {
        assert_eq!(clip("abc", 5), "abc");
        assert_eq!(clip("abcdef", 3), "abc…");
        assert_eq!(clip("a\nb\u{1b}c", 10), "a?b?c");
    }

    #[test]
    fn timestamps() {
        assert_eq!(rfc3339_millis(UNIX_EPOCH), "1970-01-01T00:00:00.000Z");
        let t = UNIX_EPOCH + Duration::from_millis(1_798_059_784_123);
        assert_eq!(rfc3339_millis(t), "2026-12-23T21:03:04.123Z");
        let leap = UNIX_EPOCH + Duration::from_secs(951_782_400); // 2000-02-29
        assert_eq!(rfc3339_millis(leap), "2000-02-29T00:00:00.000Z");
    }
}
