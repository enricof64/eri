// SPDX-License-Identifier: MPL-2.0
//! The Apple configuration profile (`.mobileconfig`) that adds the contacts and calendar accounts in one step.
//!
//! STRUCTURE ONLY, from Apple's published configuration-profile payload keys: one `Configuration` with a CardDAV account and a
//! CalDAV account for one person. What it holds, and what it never does:
//! - the host comes from the **configured base URL**, never from a request header: a profile fetched through a wrong host must not
//!   point a phone at it;
//! - the password is the device token the caller gives (`eri-pim token-add`, a token of its own for this device, revocable): no
//!   shared secret, no person's password; the caller passes it on stdin so it is in no command line or log;
//! - identifiers (`PayloadIdentifier`, the payload UUIDs) are derived from host, person and kind, so installing it again replaces the
//!   accounts instead of adding a second set; the profile's own UUID is derived too (nothing here needs a random source);
//! - it is not signed (iOS says so when it is installed); signing is a decision for later;
//! - the shared collections of a person are inside their own home (`<owner>~<slug>`), so ONE account per service is enough: there
//!   is no account per group.
//!
//! Needs no database: it is a pure function of its inputs.

use sha2::{Digest, Sha256};

#[derive(Debug, Clone)]
pub struct Spec<'a> {
    /// `https://dav.example.test` or `https://dav.example.test:8443`: the public address of the DAV listener
    pub base_url: &'a str,
    pub person: &'a str,
    /// what the person calls the account on the phone
    pub display_name: &'a str,
    /// the device token (shown once by `token-add`)
    pub token: &'a str,
}

#[derive(Debug, PartialEq, Eq)]
pub enum ProfileError {
    /// not `https://host[:port]` (a profile with a plain-HTTP account would send the token in clear)
    BaseUrl,
    Person,
    Token,
}

impl std::fmt::Display for ProfileError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            ProfileError::BaseUrl => {
                "the base URL must be https://host or https://host:port, nothing after it"
            }
            ProfileError::Person => {
                "the person must be a name made of letters, digits, dots, dashes and underscores"
            }
            ProfileError::Token => "a device token is required (read from standard input)",
        })
    }
}

fn host_port(base: &str) -> Result<(String, u16), ProfileError> {
    let rest = base.strip_prefix("https://").ok_or(ProfileError::BaseUrl)?;
    let rest = rest.trim_end_matches('/');
    if rest.is_empty() || rest.contains(['/', '?', '#', '@', ' ']) {
        return Err(ProfileError::BaseUrl);
    }
    let (host, port) = match rest.rsplit_once(':') {
        Some((h, p)) => (h, p.parse::<u16>().map_err(|_| ProfileError::BaseUrl)?),
        None => (rest, 443),
    };
    if host.is_empty()
        || !host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')
    {
        return Err(ProfileError::BaseUrl);
    }
    Ok((host.to_ascii_lowercase(), port))
}

fn esc(s: &str) -> String {
    s.chars()
        .map(|c| match c {
            '&' => "&amp;".to_string(),
            '<' => "&lt;".to_string(),
            '>' => "&gt;".to_string(),
            '"' => "&quot;".to_string(),
            '\'' => "&apos;".to_string(),
            c if (c as u32) < 0x20 => String::new(),
            c => c.to_string(),
        })
        .collect()
}

/// A UUID derived from what identifies the thing, so the same inputs give the same profile and a re-install replaces.
fn uuid_of(parts: &[&str]) -> String {
    let mut h = Sha256::new();
    for p in parts {
        h.update(p.as_bytes());
        h.update([0]);
    }
    let d = h.finalize();
    let mut b = [0u8; 16];
    b.copy_from_slice(&d[..16]);
    b[6] = (b[6] & 0x0f) | 0x50; // version 5 style: derived, not random
    b[8] = (b[8] & 0x3f) | 0x80;
    let x: Vec<String> = b.iter().map(|v| format!("{v:02X}")).collect();
    format!(
        "{}-{}-{}-{}-{}",
        x[0..4].concat(),
        x[4..6].concat(),
        x[6..8].concat(),
        x[8..10].concat(),
        x[10..16].concat()
    )
}

/// The profile as an XML property list.
pub fn render(s: &Spec) -> Result<String, ProfileError> {
    let (host, port) = host_port(s.base_url)?;
    if s.person.is_empty()
        || !s
            .person
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'))
    {
        return Err(ProfileError::Person);
    }
    if s.token.trim().is_empty() {
        return Err(ProfileError::Token);
    }
    let ident = format!("io.eri.pim.{host}.{}", s.person);
    let principal = format!("/dav/principals/{}/", s.person);
    let name = if s.display_name.is_empty() {
        s.person
    } else {
        s.display_name
    };
    let account = |kind: &str, ptype: &str, label: &str| {
        let id = format!("{ident}.{kind}");
        format!(
            "\t\t<dict>\n\t\t\t<key>PayloadType</key><string>{ptype}</string>\n\t\t\t<key>PayloadVersion</key><integer>1</integer>\n\t\t\t<key>PayloadIdentifier</key><string>{}</string>\n\t\t\t<key>PayloadUUID</key><string>{}</string>\n\t\t\t<key>PayloadDisplayName</key><string>{}</string>\n\t\t\t<key>PayloadOrganization</key><string>ERI</string>\n\t\t\t<key>{label}AccountDescription</key><string>{}</string>\n\t\t\t<key>{label}HostName</key><string>{}</string>\n\t\t\t<key>{label}Port</key><integer>{port}</integer>\n\t\t\t<key>{label}PrincipalURL</key><string>{}</string>\n\t\t\t<key>{label}UseSSL</key><true/>\n\t\t\t<key>{label}Username</key><string>{}</string>\n\t\t\t<key>{label}Password</key><string>{}</string>\n\t\t</dict>\n",
            esc(&id),
            uuid_of(&["payload", &id]),
            esc(name),
            esc(name),
            esc(&host),
            esc(&principal),
            esc(s.person),
            esc(s.token.trim()),
        )
    };
    Ok(format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\">\n<dict>\n\t<key>PayloadType</key><string>Configuration</string>\n\t<key>PayloadVersion</key><integer>1</integer>\n\t<key>PayloadIdentifier</key><string>{}</string>\n\t<key>PayloadUUID</key><string>{}</string>\n\t<key>PayloadDisplayName</key><string>{}</string>\n\t<key>PayloadOrganization</key><string>ERI</string>\n\t<key>PayloadRemovalDisallowed</key><false/>\n\t<key>PayloadContent</key>\n\t<array>\n{}{}\t</array>\n</dict>\n</plist>\n",
        esc(&ident),
        uuid_of(&["profile", &ident]),
        esc(name),
        account("carddav", "com.apple.carddav.account", "CardDAV"),
        account("caldav", "com.apple.caldav.account", "CalDAV"),
    ))
}

/// The content type and a file name for the download.
pub const CONTENT_TYPE: &str = "application/x-apple-aspen-config";

pub fn file_name(person: &str) -> String {
    format!("eri-pim-{person}.mobileconfig")
}
