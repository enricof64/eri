// SPDX-License-Identifier: MPL-2.0
//! ERI PIM core (native contacts and calendar): the codecs and the plain-file mirror.
//!
//! Rules this crate holds (docs/dev/eri-pim.md):
//!
//! * **Raw bytes are the truth.** A card or a calendar object is stored exactly as the client sent it. The codecs here
//!   only *read* them to derive indexes, and *write* a canonical form for tests and for the combined export files.
//!   Nothing in the service ever re-serialises a stored object before serving it.
//! * **Total on hostile input.** Every entry point takes bytes and returns `Result`; none panics (a property test checks
//!   it). Sizes, line counts and nesting are bounded by [`Limits`].
//! * **No way to contact anyone.** There is no network or mail code in this crate, and a stored calendar object may not
//!   carry an iTIP `METHOD` (RFC 4791 §5.3.2). `tests/no_send_paths.rs` keeps it that way.

pub mod content;
pub mod facts;
pub mod heatmap;
pub mod ical;
pub mod interactions_ops;
pub mod mirror;
pub mod model;
pub mod phone;
pub mod recur;
pub mod relations;
pub mod relations_ops;
pub mod tasks;
pub mod vcard;
pub mod vtz;
pub mod vtzgen;
pub mod winzones;

/// Hard bounds applied before any parsing work.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Limits {
    /// Largest accepted resource, in bytes.
    pub max_bytes: usize,
    /// Most unfolded content lines.
    pub max_lines: usize,
    /// Deepest component nesting (iCalendar).
    pub max_depth: usize,
    /// Most components in one object.
    pub max_components: usize,
}

impl Limits {
    /// Cards: the largest real card seen is a quarter of this (a photo of at most 256 KiB).
    pub const CARD: Limits = Limits {
        max_bytes: 1 << 20,
        max_lines: 20_000,
        max_depth: 1,
        max_components: 1,
    };
    /// Calendar objects: events are small; one MiB leaves room for an inline attachment.
    pub const OBJECT: Limits = Limits {
        max_bytes: 1 << 20,
        max_lines: 20_000,
        max_depth: 6,
        max_components: 2_000,
    };
}

/// Why a resource was refused. Stable codes (`code()`), never the content.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    TooLarge,
    NotUtf8,
    Nul,
    TooManyLines,
    TooDeep,
    TooManyComponents,
    BadLine,
    NotACard,
    NotACalendar,
    MultipleCards,
    TrailingData,
    UnsupportedVersion,
    ComponentMismatch,
    UnsupportedComponent,
    MixedObject,
    /// An iTIP `METHOD` property: a stored object is never a scheduling message.
    MethodPresent,
    MissingUid,
    Io(String),
    Manifest(String),
}

impl Error {
    pub fn code(&self) -> &'static str {
        match self {
            Error::TooLarge => "pim.too_large",
            Error::NotUtf8 => "pim.not_utf8",
            Error::Nul => "pim.nul_byte",
            Error::TooManyLines => "pim.too_many_lines",
            Error::TooDeep => "pim.too_deep",
            Error::TooManyComponents => "pim.too_many_components",
            Error::BadLine => "pim.bad_line",
            Error::NotACard => "pim.not_a_card",
            Error::NotACalendar => "pim.not_a_calendar",
            Error::MultipleCards => "pim.multiple_cards",
            Error::TrailingData => "pim.trailing_data",
            Error::UnsupportedVersion => "pim.unsupported_version",
            Error::ComponentMismatch => "pim.component_mismatch",
            Error::UnsupportedComponent => "pim.unsupported_component",
            Error::MixedObject => "pim.mixed_object",
            Error::MethodPresent => "pim.method_present",
            Error::MissingUid => "pim.missing_uid",
            Error::Io(_) => "pim.io",
            Error::Manifest(_) => "pim.manifest",
        }
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.code())
    }
}

impl std::error::Error for Error {}

/// The strong entity tag of a stored resource: a hash of its bytes, quoted. It changes if and only if the bytes change.
pub fn etag(raw: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    let d = Sha256::digest(raw);
    let mut s = String::with_capacity(2 + 64);
    s.push('"');
    for b in d.iter() {
        s.push_str(&format!("{b:02x}"));
    }
    s.push('"');
    s
}
