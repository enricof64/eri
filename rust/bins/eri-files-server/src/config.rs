// SPDX-License-Identifier: MPL-2.0
//! Configuration, read once at start-up from environment variables (the `eri-config` conventions:
//! `NAME_FILE` for secrets, switches `1/true/yes`, comma lists). A setting that is wrong stops the
//! service; the message names the variable, never its value.

use eri_config::{Source, flag, get, get_or, list, parse_or, secret};
use eri_files_core::StoreConfig;
use eri_files_core::compat::Compat;
use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct Config {
    /// `ERI_FILES_VOLUMES=main=/srv/files,fast=/srv/fast`: the first volume holds the index.
    pub volumes: Vec<(String, PathBuf)>,
    pub listen: String,
    /// A second listener on which the identity header of the reverse proxy is trusted. Never publish
    /// it on the host: only the authenticating proxy talks to it (the dashboard's 8769/8770 pattern).
    pub internal_listen: Option<String>,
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
    /// Largest snapshot, active snapshots per person, and bytes of active snapshots per person.
    pub share_max_bytes: u64,
    pub share_max_active: u64,
    pub share_quota_bytes: u64,
    /// The longest total life of a link (creation plus extensions), in seconds: 30 to 180 days, default 180.
    pub share_max_life_secs: i64,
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
            public_links: flag(src, "ERI_FILES_PUBLIC_LINKS"),
            share_volume,
            share_events_dir: get(src, "ERI_FILES_SHARE_EVENTS_DIR").map(PathBuf::from),
            share_scan_url: get(src, "ERI_FILES_SHARE_SCAN_URL"),
            share_scan_token: sec("ERI_FILES_SHARE_SCAN_TOKEN")?,
            share_public_url: get(src, "ERI_FILES_SHARE_PUBLIC_URL")
                .map(|u| u.trim_end_matches('/').to_owned())
                .filter(|u| u.starts_with("https://") || u.starts_with("http://")),
            share_max_bytes: num("ERI_FILES_SHARE_MAX_MB", 2048)? * 1024 * 1024,
            share_max_active: num("ERI_FILES_SHARE_MAX_ACTIVE", 20)?,
            share_max_life_secs: i64::try_from(num("ERI_FILES_SHARE_MAX_LIFE_DAYS", 180)?)
                .unwrap_or(180)
                .clamp(30, 180)
                * 86_400,
            share_notify_url: get(src, "ERI_FILES_SHARE_NOTIFY_URL"),
            share_notify_token: sec("ERI_FILES_SHARE_NOTIFY_TOKEN")?,
            share_quota_bytes: num("ERI_FILES_SHARE_QUOTA_MB", 20 * 1024)? * 1024 * 1024,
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
}
