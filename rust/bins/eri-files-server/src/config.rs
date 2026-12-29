// SPDX-License-Identifier: MPL-2.0
//! Configuration, read once at start-up from environment variables (the `eri-config` conventions:
//! `NAME_FILE` for secrets, switches `1/true/yes`, comma lists). A setting that is wrong stops the
//! service; the message names the variable, never its value.

use eri_config::{Source, flag, get, get_or, list, parse_or, secret};
use eri_files_core::StoreConfig;
use eri_files_core::compat::Compat;
use std::path::PathBuf;

/// The longest life of a public link, in days: the ceiling of `ERI_FILES_SHARE_MAX_LIFE_DAYS` (the setting can only go lower).
pub const MAX_LIFE_DAYS: i64 = 90;

/// Limits of one person on public links (`ERI_FILES_SHARE_PERSON_LIMITS`). A field that is absent falls back to the instance value;
/// `0` is "no limit for this person".
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct PersonLimits {
    pub max_bytes: Option<u64>,
    pub max_active: Option<u64>,
    pub quota_bytes: Option<u64>,
    /// Links this person may create per hour (`rate_per_hour`).
    pub rate_per_hour: Option<u64>,
}

/// What applies to one person after the instance values and the person's own overrides: `None` = no limit.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ShareLimits {
    pub max_bytes: Option<u64>,
    pub max_active: Option<u64>,
    pub quota_bytes: Option<u64>,
}

fn nz(v: u64) -> Option<u64> {
    (v > 0).then_some(v)
}

/// `1/true/yes` on, `0/false/no/off` off, unset = on. Anything else stops the service: a typo must not silently turn the scan off.
fn parse_flag_default_on(v: Option<&str>) -> Result<bool, String> {
    match v.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        None | Some("" | "1" | "true" | "yes" | "on") => Ok(true),
        Some("0" | "false" | "no" | "off") => Ok(false),
        Some(_) => Err("ERI_FILES_SHARE_SCAN: expected 1 or 0".into()),
    }
}

/// What a public link does with a file the scanner cannot take (too big for it): `ERI_FILES_SHARE_SCAN_OVER_LIMIT`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OverLimit {
    /// The link is created and that file is marked "not scanned" (the default).
    AllowUnscanned,
    /// The link is refused (422 `unscanned`).
    Block,
}

fn parse_over_limit(v: Option<&str>) -> Result<OverLimit, String> {
    match v.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        None | Some("" | "allow_unscanned") => Ok(OverLimit::AllowUnscanned),
        Some("block") => Ok(OverLimit::Block),
        Some(_) => Err("ERI_FILES_SHARE_SCAN_OVER_LIMIT: expected allow_unscanned or block".into()),
    }
}

/// `{"alice":"Alice"}`: plain first names, at most 60 characters, no control characters.
fn parse_names(v: Option<&str>) -> Result<std::collections::HashMap<String, String>, String> {
    let Some(t) = v.map(str::trim).filter(|t| !t.is_empty()) else {
        return Ok(Default::default());
    };
    let bad = || "ERI_FILES_SHARE_SHARER_NAMES: expected {\"name\":\"Display name\"}".to_owned();
    let j: serde_json::Value = serde_json::from_str(t).map_err(|_| bad())?;
    let mut out = std::collections::HashMap::new();
    for (k, v) in j.as_object().ok_or_else(bad)? {
        let n = v.as_str().ok_or_else(bad)?.trim();
        if n.is_empty()
            || n.chars().count() > 60
            || n.chars().any(char::is_control)
            || eri_share_core::names::has_bidi(n)
        {
            return Err(bad());
        }
        out.insert(k.clone(), n.to_owned());
    }
    Ok(out)
}

/// `{"alice":{"max_mb":500,"max_active":5,"quota_mb":2048},"bob":{"max_active":0}}`: the keys are the sign-in names (scopes).
fn parse_person_limits(
    v: Option<&str>,
) -> Result<std::collections::HashMap<String, PersonLimits>, String> {
    let Some(t) = v.map(str::trim).filter(|t| !t.is_empty()) else {
        return Ok(Default::default());
    };
    let bad = || {
        "ERI_FILES_SHARE_PERSON_LIMITS: expected {\"name\":{\"max_mb\":n,\"max_active\":n,\"quota_mb\":n,\"rate_per_hour\":n}}".to_owned()
    };
    let j: serde_json::Value = serde_json::from_str(t).map_err(|_| bad())?;
    let obj = j.as_object().ok_or_else(bad)?;
    let mut out = std::collections::HashMap::new();
    for (who, lim) in obj {
        let lim = lim.as_object().ok_or_else(bad)?;
        let mut pl = PersonLimits::default();
        for (k, v) in lim {
            let n = v.as_u64().ok_or_else(bad)?;
            match k.as_str() {
                "max_mb" => pl.max_bytes = Some(n.saturating_mul(1024 * 1024)),
                "max_active" => pl.max_active = Some(n),
                "quota_mb" => pl.quota_bytes = Some(n.saturating_mul(1024 * 1024)),
                "rate_per_hour" => pl.rate_per_hour = Some(n),
                _ => return Err(bad()),
            }
        }
        out.insert(who.clone(), pl);
    }
    Ok(out)
}

#[derive(Clone, Debug)]
pub struct Config {
    /// `ERI_FILES_VOLUMES=main=/srv/files,fast=/srv/fast`: the first volume holds the index.
    pub volumes: Vec<(String, PathBuf)>,
    pub listen: String,
    /// A second listener on which the identity header of the reverse proxy is trusted. Never publish
    /// it on the host: only the authenticating proxy talks to it (the dashboard's 8769/8770 pattern).
    pub internal_listen: Option<String>,
    /// `ERI_FILES_INTERNAL_SECRET` (or `_FILE`): when set, the identity header counts on the internal listener only on a request that
    /// also carries this value in `X-Eri-Proxy-Secret`. Defence in depth: the network is the first wall, this is the second.
    pub internal_secret: Option<String>,
    /// `ERI_FILES_INTERNAL_PEERS`: addresses or networks whose requests may use the identity header (compared with the connection's
    /// peer address, never a forwarded header). Empty: no check.
    pub internal_peers: Vec<crate::wopi::Cidr>,
    pub identity_header: String,
    pub identity_shared_scopes: Vec<String>,
    /// JSON object `{"person@example.org": "alice"}`: what the identity header (an e-mail) means in scopes.
    pub identity_map_file: Option<PathBuf>,
    /// eri-brain-api, where `sbmcp_` tokens are verified (`POST /v1/mcp-tokens/verify`).
    pub brain_api: Option<String>,
    pub compat_file: Option<PathBuf>,
    pub ocr_url: Option<String>,
    pub llm_url: Option<String>,
    pub llm_key: Option<String>,
    pub llm_model: String,
    /// The RAG writer (stage 6). OFF unless `ERI_FILES_STAGE6=on` AND `ERI_FILES_RAG_URL` is set.
    pub rag_url: Option<String>,
    pub rag_token: Option<String>,
    pub stage6: bool,
    /// `ERI_FILES_ASK=on`: `POST /v1/files/ask` answers questions over the documents the caller may read, through the RAG
    /// search. Off by default; needs `ERI_FILES_RAG_URL` (and the index that stage 6 writes).
    pub ask: bool,
    /// `ERI_FILES_SORT` (default ON; `0/false/no/off` is the kill switch): the "To sort" inbox and its suggestions
    /// (`/v1/files/sort`, docs/dev/eri-files-sort.md). Off, the routes answer 404 like any route that does not exist.
    pub sort: bool,
    pub pipeline: bool,
    pub workers: usize,
    pub scan_interval_secs: u64,
    pub maintenance_hour_utc: u32,
    pub review_threshold: f64,
    pub max_upload: u64,
    /// `ERI_FILES_MAX_OPEN_UPLOADS_PER_PERSON` (default 16) and `ERI_FILES_MAX_OPEN_UPLOADS` (default 128): resumable uploads
    /// that may be open at once, per person and on the whole server. Each one reserves its declared size against quota and disk.
    pub max_open_uploads_person: usize,
    pub max_open_uploads: usize,
    /// `ERI_FILES_REQUEST_TIMEOUT_SECS` (default 120): the longest a request that carries no body upload (a listing, a search,
    /// a PROPFIND, a DELETE) may take before it is answered 503. Uploads (PUT, PATCH, POST) are not cut by it: they have the idle limit.
    pub request_timeout_secs: u64,
    /// `ERI_FILES_BODY_IDLE_SECS` (default 60): a request body that sends nothing for this long is aborted, so a stalled or
    /// deliberately slow client cannot hold a connection (and a staging file) for ever.
    pub body_idle_secs: u64,
    /// `ERI_FILES_RUNTIME_THREADS` (default: the CPUs, between 2 and 16) and `ERI_FILES_BLOCKING_THREADS` (default 32): the async
    /// workers and the pool for the blocking work (SQLite, file system).
    pub runtime_threads: usize,
    pub blocking_threads: usize,
    /// `ERI_FILES_EXTERNAL_WRITES=report` (default): the periodic scan reports content changes made
    /// outside ERI Files instead of adopting them; `accept` adopts them (the pre-F1b behaviour).
    pub external_report: bool,
    /// `ERI_FILES_FOLDER_SHARING=1`: a folder of a space can be shared on its own (docs/dev/eri-files-folder-sharing.md). OFF by default:
    /// with it off, folder grants are never read as access and the folder-sharing routes answer 404.
    pub folder_sharing: bool,
    /// `ERI_FILES_FOLDER_LINKS=1`: the Projects space (SPEC 1012): links from a project folder to folders elsewhere, favourites. OFF by
    /// default: with it off those routes answer 404.
    pub folder_links: bool,
    /// `ERI_FILES_PUBLIC_LINKS=1`: owners can publish a snapshot for people outside, through the public gateway
    /// (docs/dev/eri-files-share-links.md). OFF by default: with it off the `/v1/share-links` routes answer 404.
    pub public_links: bool,
    /// Where the bundles are written: the volume's `.eri/shares` (the gateway mounts only that, read-only).
    pub share_volume: String,
    /// The gateway's event directory, mounted READ-ONLY here: the source of the owner's access report.
    pub share_events_dir: Option<PathBuf>,
    /// The attachment gate (`POST /v1/scan`): every file of a snapshot goes through it when set.
    pub share_scan_url: Option<String>,
    pub share_scan_token: Option<String>,
    /// Public base of the gateway (`https://share.example`, no trailing slash): the answers then carry the full `url` of a link.
    pub share_public_url: Option<String>,
    /// `ERI_FILES_SHARE_SCAN` (default ON): a public link is created only when every file went through the gate and came back clean;
    /// a file that cannot be scanned (no gate configured, the gate does not answer, too big to scan) refuses the link.
    pub share_scan: bool,
    /// `ERI_FILES_SHARE_SCAN_OVER_LIMIT` (default `allow_unscanned`): a file the scanner cannot take (above its size limit) is published
    /// marked "not scanned", or (`block`) refuses the link. A scanner that is down or times out is NOT this case: it stays fail closed.
    pub share_over_limit: OverLimit,
    /// `ERI_FILES_SHARE_SCAN_MAX_MB` (default 2000, the gate's `ATTACH_MAXSCAN_BYTES` in MiB): the gate's own limit (`ATTACH_MAXSCAN_BYTES`); a bigger file is not even sent.
    pub share_scan_max_bytes: u64,
    /// Instance limits: largest snapshot, active snapshots per person, bytes of active snapshots per person. 0 = no limit, and 0 is
    /// the default: these are policy, set only when the owner of the installation wants them.
    pub share_max_bytes: u64,
    pub share_max_active: u64,
    /// `ERI_FILES_SHARE_SHOW_SHARER_NAME` (default ON): the public page says "<first name> shared files with you". Off: it stays neutral.
    pub share_show_name: bool,
    /// `ERI_FILES_SHARE_SHARER_NAMES`: `{"alice":"Alice"}`, the name shown for a sign-in name (the identity has no display name of its own).
    pub share_names: std::collections::HashMap<String, String>,
    /// `ERI_FILES_SHARE_RATE_PER_HOUR` (default 120, 0 = no limit): links one person may create per hour. Generous on purpose: it
    /// only stops a loop, never a person.
    pub share_rate_per_hour: u64,
    pub share_quota_bytes: u64,
    /// The same three limits for one person (`ERI_FILES_SHARE_PERSON_LIMITS`), over the instance values (0 = no limit for that person).
    pub share_person: std::collections::HashMap<String, PersonLimits>,
    /// The longest total life of a link (creation plus extensions), in seconds: 1 to 90 days, default 90.
    pub share_max_life_secs: i64,
    /// `ERI_FILES_SHARE_DEFAULT_DAYS` (default 7, never above the ceiling): the life a link gets when its creator does not ask for one.
    pub share_default_days: i64,
    /// Where the creator is told that somebody else extended a link (best effort): `POST` of a small JSON, optional bearer.
    pub share_notify_url: Option<String>,
    pub share_notify_token: Option<String>,
    /// `ERI_FILES_NOTIFY_URL` + `ERI_FILES_NOTIFY_SECRETS_FILE`: where an offer of a space or a folder is announced (see `notify.rs`).
    pub notify: crate::notify::Notifier,
    /// `ERI_FILES_SESSION_JWKS_URL`: where the keys that sign the apps' short-lived session tokens are published (brain-assist
    /// `/v1/broker/jwks`). Unset = session tokens are not accepted.
    pub session_jwks_url: Option<String>,
    /// `ERI_FILES_SESSION_AUDIENCE` (default `eri-files`): must equal brain-assist's `FILES_SESSION_AUDIENCE`.
    pub session_audience: String,
    /// `ERI_FILES_SESSION_MAX_TTL` seconds (default 900): a token that lives longer between `iat` and `exp` is refused, whatever the signer says.
    pub session_max_ttl: i64,
    /// `ERI_FILES_SESSION_JWKS_MIN_GAP` seconds (default 30): the least time between two fetches of the JWKS, so unknown key ids are no amplifier.
    pub session_jwks_min_gap: u64,
    /// `ERI_FILES_ACCEPT_ERI_TOKENS`: may the long-lived ERI token (`sbmcp_`) be presented here? Default ON when no session JWKS is set (today's
    /// behaviour), OFF as soon as one is (the apps then never send it).
    pub accept_eri_tokens: bool,
    /// Image decodes that may run at once (thumbnails and previews): each can hold ~100 MB.
    pub thumb_workers: usize,
    /// Size cap of the thumbnail cache (oldest files go first).
    pub thumb_cache_bytes: u64,
    /// The WOPI host (`ERI_FILES_WOPI=1` and the `ERI_FILES_WOPI_*` settings, `wopi.rs`); `None` = off.
    pub wopi: Option<crate::wopi::WopiConfig>,
    pub store: StoreConfig,
}

impl Config {
    pub fn from_source(src: &(impl Source + ?Sized)) -> Result<Config, String> {
        let mut volumes = Vec::new();
        for v in list(src, "ERI_FILES_VOLUMES") {
            let (n, p) = v
                .split_once('=')
                .ok_or("ERI_FILES_VOLUMES must be name=/path[,name=/path]")?;
            volumes.push((n.trim().to_owned(), PathBuf::from(p.trim())));
        }
        if volumes.is_empty() {
            return Err("ERI_FILES_VOLUMES is not set".into());
        }
        let num = |k: &str, d: u64| parse_or(src, k, d).map_err(|e| e.to_string());
        let reserve = num("ERI_FILES_RESERVE_MB", 10 * 1024)? * 1024 * 1024;
        let sec = |k: &str| secret(src, k).map_err(|e| e.to_string());
        let rag_url = get(src, "ERI_FILES_RAG_URL");
        let stage6 = flag(src, "ERI_FILES_STAGE6");
        if stage6 && rag_url.is_none() {
            return Err("ERI_FILES_STAGE6 needs ERI_FILES_RAG_URL".into());
        }
        let ask = flag(src, "ERI_FILES_ASK");
        if ask && rag_url.is_none() {
            return Err("ERI_FILES_ASK needs ERI_FILES_RAG_URL".into());
        }
        let pipeline = flag(src, "ERI_FILES_PIPELINE");
        let folder_sharing = flag(src, "ERI_FILES_FOLDER_SHARING");
        let share_volume =
            get(src, "ERI_FILES_SHARE_VOLUME").unwrap_or_else(|| volumes[0].0.clone());
        if !volumes.iter().any(|(n, _)| *n == share_volume) {
            return Err("ERI_FILES_SHARE_VOLUME is not one of ERI_FILES_VOLUMES".into());
        }
        Ok(Config {
            volumes,
            listen: get_or(src, "ERI_FILES_LISTEN", "0.0.0.0:8795"),
            internal_listen: get(src, "ERI_FILES_INTERNAL_LISTEN"),
            internal_secret: {
                let v = sec("ERI_FILES_INTERNAL_SECRET")?;
                if v.as_deref().is_some_and(|s| s.len() < 24) {
                    return Err("ERI_FILES_INTERNAL_SECRET: at least 24 characters".into());
                }
                v
            },
            internal_peers: list(src, "ERI_FILES_INTERNAL_PEERS")
                .iter()
                .map(|p| {
                    crate::wopi::Cidr::parse(p).ok_or_else(|| {
                        "ERI_FILES_INTERNAL_PEERS: expected addresses or networks like 192.0.2.0/24"
                            .to_owned()
                    })
                })
                .collect::<Result<Vec<_>, _>>()?,
            identity_header: get_or(src, "ERI_FILES_IDENTITY_HEADER", "X-Eri-User")
                .to_ascii_lowercase(),
            identity_shared_scopes: list(src, "ERI_FILES_IDENTITY_SHARED_SCOPES"),
            identity_map_file: get(src, "ERI_FILES_IDENTITY_MAP_FILE").map(PathBuf::from),
            brain_api: get(src, "ERI_FILES_BRAIN_API"),
            compat_file: get(src, "ERI_FILES_COMPAT_FILE").map(PathBuf::from),
            ocr_url: get(src, "ERI_FILES_OCR_URL"),
            llm_url: get(src, "ERI_FILES_LLM_URL"),
            llm_key: sec("ERI_FILES_LLM_KEY")?,
            llm_model: get_or(src, "ERI_FILES_LLM_MODEL", "local-nothink"),
            rag_url,
            rag_token: sec("ERI_FILES_RAG_TOKEN")?,
            stage6,
            ask,
            sort: parse_flag_default_on(get(src, "ERI_FILES_SORT").as_deref())
                .map_err(|_| "ERI_FILES_SORT: expected 1 or 0".to_owned())?,
            pipeline,
            session_jwks_url: get(src, "ERI_FILES_SESSION_JWKS_URL"),
            session_audience: get_or(src, "ERI_FILES_SESSION_AUDIENCE", "eri-files"),
            session_max_ttl: i64::try_from(num("ERI_FILES_SESSION_MAX_TTL", 900)?).unwrap_or(900),
            session_jwks_min_gap: num("ERI_FILES_SESSION_JWKS_MIN_GAP", 30)?,
            accept_eri_tokens: match get(src, "ERI_FILES_ACCEPT_ERI_TOKENS") {
                Some(_) => flag(src, "ERI_FILES_ACCEPT_ERI_TOKENS"),
                None => get(src, "ERI_FILES_SESSION_JWKS_URL").is_none(),
            },
            folder_sharing,
            folder_links: flag(src, "ERI_FILES_FOLDER_LINKS"),
            public_links: flag(src, "ERI_FILES_PUBLIC_LINKS"),
            share_volume,
            share_events_dir: get(src, "ERI_FILES_SHARE_EVENTS_DIR").map(PathBuf::from),
            share_scan_url: get(src, "ERI_FILES_SHARE_SCAN_URL"),
            share_scan_token: sec("ERI_FILES_SHARE_SCAN_TOKEN")?,
            share_public_url: get(src, "ERI_FILES_SHARE_PUBLIC_URL")
                .map(|u| u.trim_end_matches('/').to_owned())
                .filter(|u| u.starts_with("https://") || u.starts_with("http://")),
            share_scan: parse_flag_default_on(get(src, "ERI_FILES_SHARE_SCAN").as_deref())?,
            share_over_limit: parse_over_limit(
                get(src, "ERI_FILES_SHARE_SCAN_OVER_LIMIT").as_deref(),
            )?,
            share_scan_max_bytes: num("ERI_FILES_SHARE_SCAN_MAX_MB", 2000)?
                .saturating_mul(1024 * 1024),
            share_max_bytes: num("ERI_FILES_SHARE_MAX_MB", 0)?.saturating_mul(1024 * 1024),
            share_max_active: num("ERI_FILES_SHARE_MAX_ACTIVE", 0)?,
            share_show_name: parse_flag_default_on(
                get(src, "ERI_FILES_SHARE_SHOW_SHARER_NAME").as_deref(),
            )
            .map_err(|_| "ERI_FILES_SHARE_SHOW_SHARER_NAME: expected 1 or 0".to_owned())?,
            share_names: parse_names(get(src, "ERI_FILES_SHARE_SHARER_NAMES").as_deref())?,
            share_rate_per_hour: num("ERI_FILES_SHARE_RATE_PER_HOUR", 120)?,
            share_person: parse_person_limits(
                get(src, "ERI_FILES_SHARE_PERSON_LIMITS").as_deref(),
            )?,
            share_max_life_secs: i64::try_from(num(
                "ERI_FILES_SHARE_MAX_LIFE_DAYS",
                MAX_LIFE_DAYS as u64,
            )?)
            .unwrap_or(MAX_LIFE_DAYS)
            .clamp(1, MAX_LIFE_DAYS)
                * 86_400,
            share_default_days: i64::try_from(num("ERI_FILES_SHARE_DEFAULT_DAYS", 7)?)
                .unwrap_or(7)
                .clamp(1, MAX_LIFE_DAYS),
            share_notify_url: get(src, "ERI_FILES_SHARE_NOTIFY_URL"),
            share_notify_token: sec("ERI_FILES_SHARE_NOTIFY_TOKEN")?,
            share_quota_bytes: num("ERI_FILES_SHARE_QUOTA_MB", 0)?.saturating_mul(1024 * 1024),
            notify: crate::notify::Notifier {
                base: get(src, "ERI_FILES_NOTIFY_URL"),
                secrets: get(src, "ERI_FILES_NOTIFY_SECRETS_FILE").map(PathBuf::from),
            },
            workers: usize::try_from(num("ERI_FILES_WORKERS", 1)?)
                .unwrap_or(1)
                .clamp(1, 8),
            scan_interval_secs: num("ERI_FILES_SCAN_INTERVAL", 900)?,
            maintenance_hour_utc: u32::try_from(num("ERI_FILES_MAINTENANCE_HOUR", 3)?)
                .unwrap_or(3)
                .min(23),
            review_threshold: parse_or(src, "ERI_FILES_REVIEW_THRESHOLD", 0.75_f64)
                .map_err(|e| e.to_string())?,
            max_upload: num("ERI_FILES_MAX_UPLOAD_MB", 50 * 1024)? * 1024 * 1024,
            max_open_uploads_person: usize::try_from(num(
                "ERI_FILES_MAX_OPEN_UPLOADS_PER_PERSON",
                16,
            )?)
            .unwrap_or(16)
            .max(1),
            max_open_uploads: usize::try_from(num("ERI_FILES_MAX_OPEN_UPLOADS", 128)?)
                .unwrap_or(128)
                .max(1),
            request_timeout_secs: num("ERI_FILES_REQUEST_TIMEOUT_SECS", 120)?.max(1),
            body_idle_secs: num("ERI_FILES_BODY_IDLE_SECS", 60)?.max(1),
            runtime_threads: usize::try_from(num(
                "ERI_FILES_RUNTIME_THREADS",
                std::thread::available_parallelism().map_or(2, |n| n.get() as u64),
            )?)
            .unwrap_or(2)
            .clamp(2, 64),
            blocking_threads: usize::try_from(num("ERI_FILES_BLOCKING_THREADS", 32)?)
                .unwrap_or(32)
                .clamp(8, 512),
            thumb_workers: usize::try_from(num("ERI_FILES_THUMB_WORKERS", 2)?)
                .unwrap_or(2)
                .clamp(1, 4),
            thumb_cache_bytes: num("ERI_FILES_THUMB_CACHE_MB", 512)? * 1024 * 1024,
            external_report: match get_or(src, "ERI_FILES_EXTERNAL_WRITES", "report").as_str() {
                "report" => true,
                "accept" => false,
                _ => return Err("ERI_FILES_EXTERNAL_WRITES must be report or accept".into()),
            },
            wopi: crate::wopi::WopiConfig::from_source(src)?,
            store: StoreConfig {
                trash_days: i64::try_from(num("ERI_FILES_TRASH_DAYS", 30)?).unwrap_or(30),
                reserve_bytes: reserve,
                auto_jobs: pipeline,
                stale_max_count: num("ERI_FILES_STALE_MAX_COUNT", 50)?,
                stale_max_ratio: parse_or(src, "ERI_FILES_STALE_MAX_RATIO", 0.2_f64)
                    .map_err(|e| e.to_string())?
                    .clamp(0.0, 1.0),
            },
        })
    }

    /// The first name the public page shows for the person who creates a link: the configured display name, else their sign-in name when it
    /// is a plain first name (letters only), capitalised. `None` (neutral title) when the switch is off or nothing sensible is known.
    pub fn share_sharer_label(&self, subject: &str) -> Option<String> {
        if !self.share_show_name {
            return None;
        }
        if let Some(n) = self.share_names.get(subject) {
            return Some(n.clone());
        }
        let plain = (2..=30).contains(&subject.chars().count())
            && subject.chars().all(|c| c.is_ascii_alphabetic())
            && subject != "all";
        plain.then(|| {
            let mut c = subject.chars();
            let first = c.next().map(|f| f.to_ascii_uppercase()).unwrap_or_default();
            format!("{first}{}", c.as_str().to_ascii_lowercase())
        })
    }

    /// The share limits of one person: their own override, else the instance value; 0 anywhere means "no limit".
    pub fn share_limits(&self, person: &str) -> ShareLimits {
        let p = self.share_person.get(person).copied().unwrap_or_default();
        ShareLimits {
            max_bytes: nz(p.max_bytes.unwrap_or(self.share_max_bytes)),
            max_active: nz(p.max_active.unwrap_or(self.share_max_active)),
            quota_bytes: nz(p.quota_bytes.unwrap_or(self.share_quota_bytes)),
        }
    }

    /// Links per hour one person may create: their own override, else the instance value; `None` = no limit.
    pub fn share_rate(&self, person: &str) -> Option<u64> {
        let p = self.share_person.get(person).copied().unwrap_or_default();
        nz(p.rate_per_hour.unwrap_or(self.share_rate_per_hour))
    }

    pub fn compat(&self) -> Result<Compat, String> {
        match &self.compat_file {
            Some(p) => {
                let t = std::fs::read_to_string(p)
                    .map_err(|e| format!("ERI_FILES_COMPAT_FILE: {e}"))?;
                Compat::from_json(&t)
            }
            None => Ok(Compat::default()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn internal_listener_hardening_settings_are_checked() {
        let v = ("ERI_FILES_VOLUMES", "main=/srv/x");
        let c = Config::from_source(&[v][..]).unwrap();
        assert!(c.internal_secret.is_none() && c.internal_peers.is_empty());
        assert!(Config::from_source(&[v, ("ERI_FILES_INTERNAL_SECRET", "short")][..]).is_err());
        assert!(Config::from_source(&[v, ("ERI_FILES_INTERNAL_PEERS", "nope")][..]).is_err());
        let ok = Config::from_source(
            &[
                v,
                (
                    "ERI_FILES_INTERNAL_SECRET",
                    "not-a-real-secret-test-value-xxxx",
                ),
                ("ERI_FILES_INTERNAL_PEERS", "192.0.2.0/24, 198.51.100.7"),
            ][..],
        )
        .unwrap();
        assert!(ok.internal_secret.is_some() && ok.internal_peers.len() == 2);
    }

    #[test]
    fn folder_sharing_is_off_unless_asked_for() {
        let base = [("ERI_FILES_VOLUMES", "main=/srv/x")];
        let off = Config::from_source(&base[..]).unwrap();
        assert!(!off.folder_sharing);
        let on = Config::from_source(
            &[
                ("ERI_FILES_VOLUMES", "main=/srv/x"),
                ("ERI_FILES_FOLDER_SHARING", "1"),
            ][..],
        )
        .unwrap();
        assert!(on.folder_sharing);
    }

    #[test]
    fn share_limits_are_off_by_default_and_a_person_can_override() {
        let base = [("ERI_FILES_VOLUMES", "main=/srv/x")];
        let c = Config::from_source(&base[..]).unwrap();
        assert_eq!(
            c.share_limits("alice"),
            ShareLimits {
                max_bytes: None,
                max_active: None,
                quota_bytes: None
            }
        );
        assert!(c.share_scan, "the scan is on unless switched off");
        assert_eq!(c.share_over_limit, OverLimit::AllowUnscanned);
        assert_eq!(c.share_scan_max_bytes, 2000 * 1024 * 1024);
        for (v, want) in [
            ("block", Some(OverLimit::Block)),
            (" Allow_Unscanned ", Some(OverLimit::AllowUnscanned)),
            ("allow", None),
        ] {
            let r = Config::from_source(
                &[
                    ("ERI_FILES_VOLUMES", "main=/srv/x"),
                    ("ERI_FILES_SHARE_SCAN_OVER_LIMIT", v),
                ][..],
            );
            assert_eq!(r.ok().map(|c| c.share_over_limit), want, "{v}");
        }
        assert_eq!(c.share_max_life_secs, 90 * 86_400);
        let c = Config::from_source(
            &[
                ("ERI_FILES_VOLUMES", "main=/srv/x"),
                ("ERI_FILES_SHARE_MAX_ACTIVE", "10"),
                ("ERI_FILES_SHARE_QUOTA_MB", "100"),
                ("ERI_FILES_SHARE_MAX_LIFE_DAYS", "400"),
                (
                    "ERI_FILES_SHARE_PERSON_LIMITS",
                    r#"{"alice":{"max_active":2,"max_mb":5},"bob":{"max_active":0}}"#,
                ),
            ][..],
        )
        .unwrap();
        assert_eq!(c.share_max_life_secs, 90 * 86_400, "never above 90 days");
        let a = c.share_limits("alice");
        assert_eq!(
            (a.max_active, a.max_bytes, a.quota_bytes),
            (Some(2), Some(5 << 20), Some(100 << 20))
        );
        let b = c.share_limits("bob");
        assert_eq!(
            (b.max_active, b.quota_bytes),
            (None, Some(100 << 20)),
            "0 is no limit for him"
        );
        assert_eq!(c.share_limits("carol").max_active, Some(10));
        for bad in ["[]", "{\"a\":{\"x\":1}}", "{\"a\":{\"max_mb\":-1}}", "nope"] {
            let r = Config::from_source(
                &[
                    ("ERI_FILES_VOLUMES", "main=/srv/x"),
                    ("ERI_FILES_SHARE_PERSON_LIMITS", bad),
                ][..],
            );
            assert!(r.is_err(), "{bad}");
        }
        let r = Config::from_source(
            &[
                ("ERI_FILES_VOLUMES", "main=/srv/x"),
                ("ERI_FILES_SHARE_SCAN", "maybe"),
            ][..],
        );
        assert!(r.is_err());
        let off = Config::from_source(
            &[
                ("ERI_FILES_VOLUMES", "main=/srv/x"),
                ("ERI_FILES_SHARE_SCAN", "off"),
            ][..],
        )
        .unwrap();
        assert!(!off.share_scan);
    }
}
