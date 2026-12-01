// SPDX-License-Identifier: AGPL-3.0-only
//! The person's list of model sources (SPEC §789.4): endpoints of this computer and API accounts, WITHOUT any key.
//!
//! One file, `local-models.json` next to `config.json`, 0600, written atomically. A key never gets here (`keys.rs`); the field names are the
//! ones of `eri model add-endpoint` (§776). Pure: validation and the file only, no Tauri types.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const FILE: &str = "local-models.json";
/// With an unknown price the caps count turns instead.
pub const DEFAULT_CAP_TURNS: u32 = 40;
pub const MAX_SOURCES: usize = 24;

#[derive(Serialize, Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Where {
    /// this computer, or an address on the person's network
    Local,
    /// the person's own account at a provider
    Api,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Source {
    pub id: String,
    pub kind: Where,
    pub label: String,
    /// `…/v1`: the OpenAI-compatible root
    pub base_url: String,
    pub model: String,
    /// tokens the server runs this model with (local), as measured by the probe or typed
    #[serde(default)]
    pub context_window: Option<u64>,
    /// US dollars per million tokens, the person's own figure; None = price unknown (never «free»)
    #[serde(default)]
    pub price_in: Option<f64>,
    #[serde(default)]
    pub price_out: Option<f64>,
    /// api only: the person agreed that their messages go to this provider (shown once, SPEC §789.7)
    #[serde(default)]
    pub consent: bool,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Sources {
    #[serde(default)]
    pub sources: Vec<Source>,
    /// the last `local` source (a saved `api` choice is never auto-selected, SPEC §789.5)
    #[serde(default)]
    pub last_local: Option<String>,
    /// the person's own llama-server and model file, for «Start» (launcher.rs); nothing is started without it
    #[serde(default)]
    pub launcher: Option<crate::local_model::launcher::Launcher>,
    /// `YYYY-MM:source id` -> dollars spent on this computer
    #[serde(default)]
    pub spend: BTreeMap<String, f64>,
}

/// Names a source may not take: they are the vocabulary of the three sources and of QuERI's providers.
const RESERVED: [&str; 8] = ["server", "eri", "local", "api", "anthropic", "google", "ollama", "all"];

pub fn id_ok(s: &str) -> bool {
    let b = s.as_bytes();
    (2..=24).contains(&b.len()) && b[0].is_ascii_lowercase() && b.iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == b'-') && !RESERVED.contains(&s)
}

pub fn model_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty() && b.len() <= 128 && b[0].is_ascii_alphanumeric() && b.iter().all(|c| c.is_ascii_alphanumeric() || b"._:/@+-".contains(c))
}

/// Scheme and host of a URL typed by the person: `(https?, host, rest)`. Userinfo, a fragment or a query are refused.
pub fn split_url(url: &str) -> Option<(bool, String)> {
    let (https, rest) = if let Some(r) = url.strip_prefix("https://") {
        (true, r)
    } else {
        (false, url.strip_prefix("http://")?)
    };
    let authority = rest.split('/').next()?;
    if authority.is_empty() || authority.contains('@') || rest.contains('#') || rest.contains('?') || url.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return None;
    }
    let host = if let Some(h) = authority.strip_prefix('[') {
        h.split(']').next()?.to_string()
    } else {
        authority.split(':').next()?.to_string()
    };
    (!host.is_empty()).then_some((https, host.to_ascii_lowercase()))
}

pub fn is_loopback(host: &str) -> bool {
    host == "localhost" || host == "::1" || host.starts_with("127.") 
}

/// 10.x, 192.168.x, 172.16-31.x, link-local or a `.local` name: the person's own network.
pub fn is_private_network(host: &str) -> bool {
    let p: Vec<u32> = host.split('.').filter_map(|x| x.parse().ok()).collect();
    if p.len() == 4 && host.split('.').count() == 4 {
        return p[0] == 10 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && (16..=31).contains(&p[1])) || (p[0] == 169 && p[1] == 254);
    }
    host.ends_with(".local")
}

/// Why a source cannot be saved, or Ok. `api` needs https (no key over a plain link); `local` needs this computer or a private address.
pub fn validate(s: &Source) -> Result<(), &'static str> {
    if !id_ok(&s.id) {
        return Err("id: 2-24 characters, a-z 0-9 and -, starting with a letter, and not a reserved word");
    }
    if s.label.trim().is_empty() || s.label.len() > 60 || s.label.chars().any(|c| c.is_control()) {
        return Err("label: 1-60 characters");
    }
    if !model_ok(&s.model) {
        return Err("model: a model id as the server lists it");
    }
    let Some((https, host)) = split_url(s.base_url.trim_end_matches('/')) else { return Err("address: http(s)://host[:port]/v1, nothing else") };
    match s.kind {
        Where::Api if !https => return Err("an API address must be https"),
        Where::Api if is_loopback(&host) || is_private_network(&host) => return Err("an API address is a provider, not this network"),
        Where::Local if !(is_loopback(&host) || is_private_network(&host)) => return Err("a local address is this computer or a private network address"),
        _ => {}
    }
    for p in [s.price_in, s.price_out].into_iter().flatten() {
        if !(p.is_finite() && (0.0..=10_000.0).contains(&p)) {
            return Err("price: dollars per million tokens, 0-10000");
        }
    }
    if s.price_in.is_some() != s.price_out.is_some() {
        return Err("price: give both the input and the output price, or neither");
    }
    if let Some(n) = s.context_window {
        if n == 0 || n > 100_000_000 {
            return Err("context: tokens");
        }
    }
    Ok(())
}

/// A local-network address in the OpenAI shape: «this address is on your network, not this computer» (SPEC §789.7).
pub fn is_off_computer(s: &Source) -> bool {
    split_url(&s.base_url).map(|(_, h)| !is_loopback(&h)).unwrap_or(false)
}

impl Sources {
    pub fn get(&self, id: &str) -> Option<&Source> {
        self.sources.iter().find(|s| s.id == id)
    }

    /// Adds or replaces by id. Replacing keeps the consent only when the address is unchanged (a new destination asks again).
    pub fn upsert(&mut self, mut s: Source) -> Result<(), String> {
        validate(&s).map_err(|e| e.to_string())?;
        s.base_url = s.base_url.trim_end_matches('/').to_string();
        match self.sources.iter().position(|x| x.id == s.id) {
            Some(i) => {
                s.consent = self.sources[i].consent && self.sources[i].base_url == s.base_url && self.sources[i].kind == s.kind;
                self.sources[i] = s;
            }
            None => {
                if self.sources.len() >= MAX_SOURCES {
                    return Err("too many sources".into());
                }
                s.consent = false;
                self.sources.push(s);
            }
        }
        Ok(())
    }

    pub fn remove(&mut self, id: &str) -> bool {
        let n = self.sources.len();
        self.sources.retain(|s| s.id != id);
        if self.last_local.as_deref() == Some(id) {
            self.last_local = None;
        }
        self.sources.len() != n
    }

    /// The person agreed (api sources only).
    pub fn consent(&mut self, id: &str) -> bool {
        match self.sources.iter_mut().find(|s| s.id == id && s.kind == Where::Api) {
            Some(s) => {
                s.consent = true;
                true
            }
            None => false,
        }
    }

    pub fn month_spent(&self, month: &str, id: &str) -> f64 {
        self.spend.get(&format!("{month}:{id}")).copied().unwrap_or(0.0)
    }

    pub fn add_spend(&mut self, month: &str, id: &str, usd: f64) {
        if usd.is_finite() && usd > 0.0 {
            *self.spend.entry(format!("{month}:{id}")).or_insert(0.0) += usd;
        }
        // only the last 13 months are kept
        let keys: Vec<String> = self.spend.keys().cloned().collect();
        if keys.len() > 13 * MAX_SOURCES {
            for k in keys.iter().take(keys.len() - 13 * MAX_SOURCES) {
                self.spend.remove(k);
            }
        }
    }
}

/// `YYYY-MM` of a unix time (civil-from-days, no time-zone library: the month of the budget is UTC's).
pub fn month_of(unix: i64) -> String {
    let z = unix.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    format!("{:04}-{:02}", if m <= 2 { y + 1 } else { y }, m)
}

pub fn path_of(config_path: &Path) -> PathBuf {
    config_path.with_file_name(FILE)
}

pub fn load(config_path: &Path) -> Sources {
    std::fs::read(path_of(config_path)).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
}

pub fn save(config_path: &Path, s: &Sources) -> Result<(), String> {
    let path = path_of(config_path);
    if let Some(d) = path.parent() {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_vec_pretty(s).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn local() -> Source {
        Source { id: "mac-qwen".into(), kind: Where::Local, label: "Qwen on this Mac".into(), base_url: "http://127.0.0.1:8181/v1".into(), model: "qwen3.8-27b".into(), context_window: Some(32768), price_in: None, price_out: None, consent: false }
    }
    fn api() -> Source {
        Source { id: "openrouter".into(), kind: Where::Api, label: "OpenRouter".into(), base_url: "https://openrouter.ai/api/v1".into(), model: "anthropic/claude-sonnet-4.6".into(), context_window: None, price_in: Some(3.0), price_out: Some(15.0), consent: false }
    }

    #[test]
    fn ids_and_models_follow_the_rules_of_eri_model_add_endpoint() {
        for ok in ["mac-qwen", "or", "openrouter2"] {
            assert!(id_ok(ok), "{ok}");
        }
        for bad in ["a", "Mac", "1x", "with space", "server", "eri", "local", "anthropic", "x".repeat(25).as_str(), "a_b"] {
            assert!(!id_ok(bad), "{bad}");
        }
        assert!(model_ok("anthropic/claude-sonnet-4.6") && model_ok("llama3:8b") && !model_ok("") && !model_ok("a b") && !model_ok("../x"));
    }

    #[test]
    fn urls_are_split_strictly() {
        assert_eq!(split_url("https://openrouter.ai/api/v1"), Some((true, "openrouter.ai".into())));
        assert_eq!(split_url("http://[::1]:8080/v1"), Some((false, "::1".into())));
        assert_eq!(split_url("http://127.0.0.1:8181/v1"), Some((false, "127.0.0.1".into())));
        for bad in ["ftp://x/v1", "https://u:p@host/v1", "https:///v1", "https://h/v1#x", "https://h/v1?k=1", "https://h /v1", "host/v1"] {
            assert_eq!(split_url(bad), None, "{bad}");
        }
    }

    #[test]
    fn local_means_this_computer_or_a_private_address_and_api_means_https_to_a_provider() {
        assert!(validate(&local()).is_ok() && validate(&api()).is_ok());
        let mut s = local();
        s.base_url = format!("http://{}.{}.7.20:8181/v1", 192, 168);
        assert!(validate(&s).is_ok() && is_off_computer(&s));
        s.base_url = "http://203.0.113.5:8181/v1".into();
        assert!(validate(&s).is_err(), "a public address is not a local source");
        s.base_url = "http://mac.local:8181/v1".into();
        assert!(validate(&s).is_ok());
        let mut a = api();
        a.base_url = "http://openrouter.ai/api/v1".into();
        assert!(validate(&a).is_err(), "no key over a plain link");
        a.base_url = "https://127.0.0.1:8443/v1".into();
        assert!(validate(&a).is_err());
        a.base_url = format!("https://{}.{}.0.5/v1", 172, 20);
        assert!(validate(&a).is_err());
        assert!(!is_off_computer(&local()));
    }

    #[test]
    fn prices_and_caps_are_checked_and_unknown_is_not_zero() {
        let mut s = api();
        s.price_out = None;
        assert!(validate(&s).is_err(), "one price alone");
        s.price_in = None;
        assert!(validate(&s).is_ok(), "no price = unknown");
        s.price_in = Some(-1.0);
        s.price_out = Some(1.0);
        assert!(validate(&s).is_err());
        s.price_in = Some(f64::NAN);
        assert!(validate(&s).is_err());
    }

    #[test]
    fn a_new_destination_asks_for_consent_again() {
        let mut all = Sources::default();
        all.upsert(api()).unwrap();
        assert!(all.consent("openrouter") && all.get("openrouter").unwrap().consent);
        let mut same = api();
        same.consent = true;
        same.model = "openai/gpt-5".into();
        all.upsert(same).unwrap();
        assert!(all.get("openrouter").unwrap().consent, "same address, only the model changed");
        let mut moved = api();
        moved.consent = true;
        moved.base_url = "https://other.example.org/v1".into();
        all.upsert(moved).unwrap();
        assert!(!all.get("openrouter").unwrap().consent, "another destination: ask again");
        assert!(!all.consent("nope"));
        let mut l = Sources::default();
        l.upsert(local()).unwrap();
        assert!(!l.consent("mac-qwen"), "consent is for api sources");
    }

    #[test]
    fn a_page_cannot_forge_consent_on_a_new_source() {
        let mut all = Sources::default();
        let mut s = api();
        s.consent = true;
        all.upsert(s).unwrap();
        assert!(!all.get("openrouter").unwrap().consent);
    }

    #[test]
    fn removal_clears_the_last_choice() {
        let mut all = Sources::default();
        all.upsert(local()).unwrap();
        all.last_local = Some("mac-qwen".into());
        assert!(all.remove("mac-qwen") && all.last_local.is_none() && !all.remove("mac-qwen"));
    }

    #[test]
    fn the_month_is_computed_without_a_calendar_library() {
        assert_eq!(month_of(0), "1970-01");
        assert_eq!(month_of(1_796_000_000), "2026-11");
        assert_eq!(month_of(1_796_083_200 - 1), "2026-11");
        assert_eq!(month_of(1_796_083_200), "2026-12");
        assert_eq!(month_of(1_798_761_600 - 1), "2026-12");
        assert_eq!(month_of(1_798_761_600), "2027-01");
        assert_eq!(month_of(951_782_400), "2000-02");
    }

    #[test]
    fn spend_adds_per_month_and_source() {
        let mut all = Sources::default();
        all.add_spend("2026-11", "openrouter", 0.25);
        all.add_spend("2026-11", "openrouter", 0.5);
        all.add_spend("2026-12", "openrouter", 1.0);
        all.add_spend("2026-11", "openrouter", f64::NAN);
        all.add_spend("2026-11", "openrouter", -3.0);
        assert!((all.month_spent("2026-11", "openrouter") - 0.75).abs() < 1e-9);
        assert_eq!(all.month_spent("2026-11", "other"), 0.0);
    }

    #[test]
    fn the_file_is_private_and_never_holds_a_key() {
        let dir = std::env::temp_dir().join(format!("eri-localmodels-test-{}", std::process::id()));
        let cfg = dir.join("config.json");
        let mut all = Sources::default();
        all.upsert(local()).unwrap();
        all.upsert(api()).unwrap();
        save(&cfg, &all).unwrap();
        assert_eq!(load(&cfg), all);
        let text = std::fs::read_to_string(path_of(&cfg)).unwrap();
        assert!(!text.to_lowercase().contains("key") && !text.contains("sk-"), "no key field exists in the file");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(path_of(&cfg)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        assert_eq!(load(&dir.join("other").join("config.json")), Sources::default());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
