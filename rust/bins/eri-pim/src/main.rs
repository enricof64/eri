// SPDX-License-Identifier: MPL-2.0
//! `eri-pim`: the ERI PIM service and its commands.
//!
//! ```text
//! eri-pim serve                                   the service (API listener, DAV placeholder, mirror writer)
//! eri-pim provision <scope>                       give a person a default address book (idempotent)
//! eri-pim export --out FILE.zip                   the whole mirror as one zip
//! eri-pim rebuild <folder|zip> [--accept-edited] [--dry-run]   rebuild an EMPTY database from a mirror
//! eri-pim token-add <person> --name N             a device token for a phone or a Mac (shown once)
//! eri-pim token-list [person] | token-revoke <id>
//! eri-pim import run|verify|rollback|cutover|status ...   migrate contacts and calendars from an external source (dry run by default)
//! eri-pim profile --person P --base-url https://dav.example.test   the Apple profile (token on stdin)
//! eri-pim health                                  the container health check: GET /health on the API listener (no shell in the image)
//! eri-pim --version
//! ```
//!
//! Variables: `ERI_PIM_DATABASE_URL` (or `_FILE`), `ERI_PIM_ENABLED` (flag, off), `ERI_PIM_API_LISTEN` (default
//! `127.0.0.1:8800`), `ERI_PIM_DAV_LISTEN` (default `127.0.0.1:8801`: the CardDAV listener), `ERI_PIM_EXPORT_DIR`,
//! `ERI_PIM_DAV_ALLOW` / `ERI_PIM_TRUSTED_PROXIES` (address ranges), `ERI_PIM_DAV_RATE` (requests per token per minute, 600),
//! `ERI_PIM_DAV_LOCKOUT` (failed logins per 5 minutes before a 429, 10), `ERI_PIM_EXPORT_MAX_LAG` (300 s), `ERI_PIM_EXPORT_INTERVAL` (5 s), `ERI_PIM_TOMBSTONE_DAYS` (90, never lower) and `ERI_PIM_PRUNE_INTERVAL` (3600 s), `ERI_PIM_DEFAULT_CC` (digits, e.g. 39).
//! The service never runs DDL and exits if another writer holds the lock.

mod health;

use eri_config::Env;
use eri_pim_server::dav::{self, Dav, DavConfig, auth};
use eri_pim_server::{App, MirrorShared, actorauth, admin, mirror_writer, router, system_clock};
use eri_pim_store::Store;
use std::process::ExitCode;
use std::time::Duration;

const SERVICE: &str = "eri-pim";

fn dsn() -> Result<String, String> {
    eri_config::secret(&Env, "ERI_PIM_DATABASE_URL")
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "ERI_PIM_DATABASE_URL is not set".to_string())
}

fn store(dsn: &str) -> Result<Store, String> {
    Ok(Store::new(
        admin::pool(dsn, 8)?,
        &eri_config::get_or(&Env, "ERI_PIM_DEFAULT_CC", ""),
    ))
}

async fn serve() -> Result<(), String> {
    let dsn = dsn()?;
    let lock = admin::take_writer_lock(&dsn).await?;
    let store = store(&dsn)?;
    store.check_schema().await.map_err(|e| e.to_string())?;
    let enabled = eri_config::flag(&Env, "ERI_PIM_ENABLED")
        && store.flag_enabled().await.map_err(|e| e.to_string())?;
    let local_tz: chrono_tz::Tz = eri_config::get_or(&Env, "ERI_PIM_TZ", "UTC")
        .parse()
        .map_err(|_| "ERI_PIM_TZ is not a time zone name".to_string())?;
    let sched = eri_pim_server::sched::Sched::from_env(store.clone())?;
    let sched = std::sync::Arc::new(sched);
    // the internal API has no unsigned path: with the flag on, no valid secret means no service. (Off, nothing is served but
    // /health, so a throwaway secret stands in.)
    let secret = eri_config::secret(&Env, "ERI_PIM_ACTOR_SECRET")
        .map_err(|e| e.to_string())?
        .unwrap_or_default();
    // the Brain's task client on the DAV listener: off unless ranges are named (and then the secret must be valid)
    let actor_allow = auth::parse_cidrs(&eri_config::list(&Env, "ERI_PIM_DAV_ACTOR_ALLOW"))?;
    let dav_actor = if actor_allow.is_empty() {
        None
    } else {
        Some(std::sync::Arc::new(actorauth::ActorAuth::new(
            &secret,
            actorauth::system_now(),
        )?))
    };
    let dav_state = Dav {
        sched: sched.clone(),
        store: store.clone(),
        enabled,
        cfg: std::sync::Arc::new(DavConfig {
            allow: auth::parse_cidrs(&eri_config::list(&Env, "ERI_PIM_DAV_ALLOW"))?,
            trusted_proxies: auth::parse_cidrs(&eri_config::list(&Env, "ERI_PIM_TRUSTED_PROXIES"))?,
            local_tz,
            actor_allow,
            actor: dav_actor,
            ..DavConfig::default()
        }),
        limits: std::sync::Arc::new(auth::Limits::new(
            eri_config::parse_or(&Env, "ERI_PIM_DAV_LOCKOUT", 10u32).map_err(|e| e.to_string())?,
            eri_config::parse_or(&Env, "ERI_PIM_DAV_RATE", 600u32).map_err(|e| e.to_string())?,
        )),
        mirror: std::sync::Arc::new(MirrorShared::default()),
    };
    let auth = match actorauth::ActorAuth::new(&secret, actorauth::system_now()) {
        Ok(a) => match eri_config::secret(&Env, "ERI_PIM_ADMIN_SECRET")
            .map_err(|e| e.to_string())?
            .filter(|s| !s.is_empty())
        {
            Some(adm) => a.with_admin_secret(&adm)?,
            None => {
                if enabled {
                    eri_obs::tracing::warn!(
                        "ERI_PIM_ADMIN_SECRET is not set: the administrative routes (erase, forget, export) verify with the same secret as the task client; set a separate secret on this service and on the orchestrator"
                    );
                }
                a
            }
        },
        Err(e) if enabled => return Err(e),
        Err(_) => actorauth::ActorAuth::new(
            &format!(
                "unused-{:x}-{:x}-padding-padding",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |d| d.as_nanos())
            ),
            actorauth::system_now(),
        )?,
    };
    let app = App {
        sched,
        auth: std::sync::Arc::new(auth),
        store,
        enabled,
        clock: system_clock(),
        mirror: dav_state.mirror.clone(),
        export_dir: eri_config::get(&Env, "ERI_PIM_EXPORT_DIR").map(Into::into),
        local_tz,
        export_max_lag_secs: eri_config::parse_or(&Env, "ERI_PIM_EXPORT_MAX_LAG", 300.0f64)
            .map_err(|e| e.to_string())?,
    };
    let interval = Duration::from_secs(
        eri_config::parse_or(&Env, "ERI_PIM_EXPORT_INTERVAL", 5u64).map_err(|e| e.to_string())?,
    );
    let api = eri_config::get_or(&Env, "ERI_PIM_API_LISTEN", "127.0.0.1:8800");
    let dav = eri_config::get_or(&Env, "ERI_PIM_DAV_LISTEN", "127.0.0.1:8801");
    let l_api = tokio::net::TcpListener::bind(&api)
        .await
        .map_err(|e| format!("bind {api}: {e}"))?;
    let l_dav = tokio::net::TcpListener::bind(&dav)
        .await
        .map_err(|e| format!("bind {dav}: {e}"))?;
    eri_obs::tracing::info!(enabled, "listening");
    if enabled {
        // birthdays and special dates as a read-only calendar: its own flag, off by default (docs/dev/eri-pim-special-dates.md).
        // Off, the derived calendar is removed BEFORE the mirror writer starts, so its first pass never writes it again.
        let pool = admin::pool(&dsn, 2)?;
        let special_dates = eri_config::flag(&Env, "ERI_PIM_SPECIAL_DATES");
        if !special_dates {
            eri_pim_dates::purge(&pool).await?;
        }
        // task deadlines as a read-only calendar: its own flag, off by default (docs/dev/eri-pim-due-calendar.md). Same rule: off
        // removes only the derived calendar, before the mirror writer starts.
        let due_calendar = eri_config::flag(&Env, "ERI_PIM_DUE_CALENDAR");
        if !due_calendar {
            eri_pim_dates::purge_due(&pool).await?;
        }
        tokio::spawn(mirror_writer::run(app.clone(), interval));
        // old tombstones: the floor of the sync tokens moves up, a device below it starts over (never under 90 days)
        eri_pim_server::ops::spawn_pruner(
            app.store.clone(),
            app.mirror.clone(),
            eri_config::parse_or(&Env, "ERI_PIM_TOMBSTONE_DAYS", 90i64)
                .map_err(|e| e.to_string())?,
            Duration::from_secs(
                eri_config::parse_or(&Env, "ERI_PIM_PRUNE_INTERVAL", 3600u64)
                    .map_err(|e| e.to_string())?
                    .max(60),
            ),
            app.export_dir.is_some(),
        );
        if due_calendar {
            let every = Duration::from_secs(
                eri_config::parse_or(&Env, "ERI_PIM_DUE_CALENDAR_INTERVAL", 60u64)
                    .map_err(|e| e.to_string())?
                    .max(5),
            );
            let name = eri_config::get_or(
                &Env,
                "ERI_PIM_DUE_CALENDAR_NAME",
                eri_pim_dates::DUE_DISPLAY_NAME,
            );
            let tz = app.local_tz;
            let pool = pool.clone();
            let mirror = app.mirror.clone();
            tokio::spawn(async move {
                loop {
                    match eri_pim_dates::reconcile_due(&pool, &name, tz).await {
                        Ok(s) if s.put + s.deleted > 0 => mirror.wake.notify_one(),
                        Ok(_) => {}
                        Err(_) => eri_obs::tracing::error!("task deadlines: the pass failed"),
                    }
                    tokio::time::sleep(every).await;
                }
            });
        }
        if special_dates {
            let every = Duration::from_secs(
                eri_config::parse_or(&Env, "ERI_PIM_SPECIAL_DATES_INTERVAL", 60u64)
                    .map_err(|e| e.to_string())?
                    .max(5),
            );
            let mirror = app.mirror.clone();
            tokio::spawn(async move {
                loop {
                    match eri_pim_dates::reconcile(&pool).await {
                        Ok(s) if s.put + s.deleted > 0 => mirror.wake.notify_one(),
                        Ok(_) => {}
                        Err(_) => eri_obs::tracing::error!("special dates: the pass failed"),
                    }
                    tokio::time::sleep(every).await;
                }
            });
        }
    }
    // the lock lives on its own connection: if that connection is lost another writer could start, so stop
    let guard = tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(10)).await;
            if !lock.alive().await {
                eri_obs::tracing::error!("the writer lock connection is lost: stopping");
                std::process::exit(2);
            }
        }
    });
    let a = axum::serve(l_api, router(app));
    let d = axum::serve(
        l_dav,
        dav::router(dav_state).into_make_service_with_connect_info::<std::net::SocketAddr>(),
    );
    tokio::select! {
        r = a => r.map_err(|e| e.to_string()),
        r = d => r.map_err(|e| e.to_string()),
        _ = guard => Err("the writer-lock watcher stopped".into()),
    }
}

async fn command(args: &[String]) -> Result<u8, String> {
    let dsn = dsn()?;
    let store = store(&dsn)?;
    store.check_schema().await.map_err(|e| e.to_string())?;
    // `export` only reads (one consistent snapshot) and may run beside the service, so a backup job can use it; `provision` and
    // `rebuild` write and take the writer lock, which a running service holds
    let _lock = if matches!(
        args.first().map(String::as_str),
        Some("provision" | "rebuild")
    ) {
        Some(admin::take_writer_lock(&dsn).await?)
    } else {
        None
    };
    match args.first().map(String::as_str) {
        Some("provision") => {
            let scope = args.get(1).ok_or("usage: eri-pim provision <scope>")?.to_lowercase();
            let id = store.provision_scope(&scope).await.map_err(|e| e.to_string())?;
            println!("address book {id} ready for the scope");
            Ok(0)
        }
        Some("token-add") => {
            let person = args.get(1).ok_or("usage: eri-pim token-add <person> --name N")?.to_lowercase();
            let name = args.iter().position(|a| a == "--name").and_then(|i| args.get(i + 1)).ok_or("usage: eri-pim token-add <person> --name N")?;
            let token = auth::new_token()?;
            let id = store.token_create(&person, name, &auth::hash_token(&token)).await.map_err(|e| e.to_string())?;
            println!("token {id} for {person}. Shown once, it cannot be read back:\n{token}");
            Ok(0)
        }
        Some("token-list") => {
            for t in store.token_list(args.get(1).map(String::as_str)).await.map_err(|e| e.to_string())? {
                println!("{}\t{}\t{}\tcreated {}\tlast used {}\t{}", t.id, t.person, t.name, t.created_at, t.last_used_at.as_deref().unwrap_or("never"), if t.revoked { "REVOKED" } else { "active" });
            }
            Ok(0)
        }
        Some("token-revoke") => {
            let id: i64 = args.get(1).and_then(|v| v.parse().ok()).ok_or("usage: eri-pim token-revoke <id>")?;
            println!("{}", if store.token_revoke(id).await.map_err(|e| e.to_string())? { "revoked" } else { "no such active token" });
            Ok(0)
        }
        Some("export") => {
            let out = args.iter().position(|a| a == "--out").and_then(|i| args.get(i + 1)).ok_or("usage: eri-pim export --out FILE.zip")?;
            let b = admin::export_bytes(&store).await?;
            std::fs::write(out, &b).map_err(|_| "cannot write the zip".to_string())?;
            println!("exported {} bytes", b.len());
            Ok(0)
        }
        Some("rebuild") => {
            let src = args.get(1).ok_or("usage: eri-pim rebuild <folder|zip> [--accept-edited] [--dry-run]")?;
            let files = admin::read_source(std::path::Path::new(src))?;
            let o = admin::rebuild(&store, &files, args.iter().any(|a| a == "--accept-edited"), args.iter().any(|a| a == "--dry-run")).await?;
            for l in &o.report_lines {
                println!("{l}");
            }
            println!("{} people, {} collections, {} items{}", o.people, o.collections, o.items, if args.iter().any(|a| a == "--dry-run") { " (dry run: nothing written)" } else { " restored" });
            Ok(if o.needs_attention { 3 } else { 0 })
        }
        _ => Err("commands: serve | provision <scope> | export --out FILE | rebuild <folder|zip> [--accept-edited] [--dry-run]".into()),
    }
}

/// `eri-pim profile --person P --base-url https://dav.example.test [--name N] < token`: the Apple profile on stdout. No database.
/// The token is read from standard input, so it is in no argument list.
fn profile_command(args: &[String]) -> Result<u8, String> {
    let get = |k: &str| {
        args.iter()
            .position(|a| a == k)
            .and_then(|i| args.get(i + 1))
            .cloned()
    };
    let (Some(person), Some(base)) = (get("--person"), get("--base-url")) else {
        return Err("usage: eri-pim profile --person P --base-url https://dav.example.test [--name N]   (the device token on standard input)".into());
    };
    let mut token = String::new();
    std::io::Read::read_to_string(&mut std::io::stdin(), &mut token)
        .map_err(|_| "cannot read the token".to_string())?;
    let name = get("--name").unwrap_or_default();
    let p = eri_pim_server::profile::render(&eri_pim_server::profile::Spec {
        base_url: &base,
        person: &person,
        display_name: &name,
        token: &token,
    })
    .map_err(|e| e.to_string())?;
    print!("{p}");
    Ok(0)
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if matches!(
        args.first().map(String::as_str),
        Some("--version" | "version")
    ) {
        println!("{SERVICE} {}", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    }
    eri_obs::init(SERVICE);
    let rt = match tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
    {
        Ok(r) => r,
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            return ExitCode::FAILURE;
        }
    };
    let r = rt.block_on(async {
        match args.first().map(String::as_str) {
            Some("serve") | None => serve().await.map(|()| 0),
            // the migration tooling (docs/operate/pim-migration.md): reads bundles from files, never opens a connection to a source
            Some("import") => {
                let out = eri_pim_server::import_cmd::run(&dsn()?, &args[1..]).await?;
                for l in &out.lines {
                    println!("{l}");
                }
                Ok(out.code)
            }
            Some("profile") => profile_command(&args),
            Some("health") => health::run(),
            _ => command(&args).await,
        }
    });
    match r {
        Ok(0) => ExitCode::SUCCESS,
        Ok(n) => ExitCode::from(n),
        Err(e) => {
            eprintln!("{SERVICE}: {e}");
            ExitCode::FAILURE
        }
    }
}
