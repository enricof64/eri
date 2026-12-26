// SPDX-License-Identifier: MPL-2.0
//! The versioned JSON contract: one envelope in, one envelope out. The wrapper
//! binary only moves bytes; everything else (parsing, validation, limits,
//! dispatch) lives here so any host can embed the same contract.

use std::time::Instant;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::error::EngineError;
use crate::forecast::{self, fire, projection, whatif};
use crate::limits::ExecCtx;
use crate::perf;

pub const SCHEMA: &str = "eri.finance.engine/1";
pub const MAX_REQUEST_BYTES: usize = 8 * 1024 * 1024;
pub const OPS: [&str; 11] = [
    "performance",
    "performance_series",
    "forecast",
    "projection",
    "whatif",
    "fire",
    "tax_estimate",
    "cf_forecast",
    "cf_goal_eta",
    "cf_debt_payoff",
    "cf_coverage",
];

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    schema: String,
    op: String,
    #[serde(default)]
    id: Option<String>,
    #[serde(default)]
    params: Value,
}

#[derive(Serialize)]
struct Meta {
    engine_version: &'static str,
    elapsed_ms: u64,
}

#[derive(Serialize)]
struct OkBody<'a, T: Serialize> {
    schema: &'static str,
    ok: bool,
    op: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    id: Option<&'a str>,
    result: T,
    meta: Meta,
}

#[derive(Serialize)]
struct ErrBody<'a> {
    schema: &'static str,
    ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    op: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    id: Option<&'a str>,
    error: &'a EngineError,
    meta: Meta,
}

fn parse<T: for<'de> Deserialize<'de>>(params: Value) -> Result<T, EngineError> {
    serde_json::from_value(params)
        .map_err(|e| EngineError::invalid("params", format!("malformed params: {e}")))
}

fn to_json<T: Serialize>(
    op: &str,
    id: Option<&str>,
    r: Result<T, EngineError>,
    t0: Instant,
) -> (Vec<u8>, bool) {
    let meta = Meta {
        engine_version: env!("CARGO_PKG_VERSION"),
        elapsed_ms: t0.elapsed().as_millis() as u64,
    };
    match r {
        Result::Ok(result) => {
            let body = OkBody {
                schema: SCHEMA,
                ok: true,
                op,
                id,
                result,
                meta,
            };
            match serde_json::to_vec(&body) {
                Result::Ok(v) => (v, true),
                Result::Err(_) => error_bytes(
                    Some(op),
                    id,
                    &EngineError::new("internal", "the result could not be serialised"),
                    t0,
                ),
            }
        }
        Result::Err(e) => error_bytes(Some(op), id, &e, t0),
    }
}

fn error_bytes(
    op: Option<&str>,
    id: Option<&str>,
    e: &EngineError,
    t0: Instant,
) -> (Vec<u8>, bool) {
    let meta = Meta {
        engine_version: env!("CARGO_PKG_VERSION"),
        elapsed_ms: t0.elapsed().as_millis() as u64,
    };
    let body = ErrBody {
        schema: SCHEMA,
        ok: false,
        op,
        id,
        error: e,
        meta,
    };
    (
        serde_json::to_vec(&body).unwrap_or_else(|_| b"{\"ok\":false}".to_vec()),
        false,
    )
}

/// Runs one request. Returns the response bytes and whether it succeeded.
/// Never panics on malformed input.
pub fn handle(input: &[u8], ctx: &ExecCtx) -> (Vec<u8>, bool) {
    let t0 = Instant::now();
    if input.len() > MAX_REQUEST_BYTES {
        return error_bytes(
            None,
            None,
            &EngineError::too_large("request", format!("larger than {MAX_REQUEST_BYTES} bytes")),
            t0,
        );
    }
    let req: Request = match serde_json::from_slice(input) {
        Result::Ok(r) => r,
        Result::Err(e) => {
            return error_bytes(
                None,
                None,
                &EngineError::new("bad_request", format!("not a valid request envelope: {e}")),
                t0,
            );
        }
    };
    let id = req.id.as_deref().filter(|s| s.len() <= 128);
    if req.schema != SCHEMA {
        return error_bytes(
            Some(&req.op),
            id,
            &EngineError::new(
                "unsupported_schema",
                format!(
                    "this engine speaks `{SCHEMA}`, got `{}`",
                    req.schema.chars().take(64).collect::<String>()
                ),
            ),
            t0,
        );
    }
    let op = req.op.as_str();
    match op {
        "performance" => {
            let r = parse::<perf::ledger::LedgerParams>(req.params)
                .and_then(|p| perf::ledger::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        "performance_series" => {
            let r = parse::<perf::SeriesParams>(req.params).and_then(|p| perf::run_series(&p));
            to_json(op, id, r, t0)
        }
        "forecast" => {
            let r =
                parse::<forecast::ForecastParams>(req.params).and_then(|p| forecast::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        "projection" => {
            let r = parse::<forecast::ForecastParams>(req.params).and_then(|p| projection::run(&p));
            to_json(op, id, r, t0)
        }
        "whatif" => {
            let r = parse::<whatif::WhatIfParams>(req.params).and_then(|p| whatif::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        "fire" => {
            let r = parse::<fire::FireParams>(req.params).and_then(|p| fire::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        "tax_estimate" => {
            let r = parse::<crate::tax::EstimateParams>(req.params)
                .and_then(|p| crate::tax::estimate(&p));
            to_json(op, id, r, t0)
        }
        "cf_forecast" => {
            let r = parse::<crate::cashflow::Params>(req.params)
                .and_then(|p| crate::cashflow::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        "cf_goal_eta" => {
            let r = parse::<crate::appendix::GoalParams>(req.params)
                .and_then(|p| crate::appendix::goal_eta(&p));
            to_json(op, id, r, t0)
        }
        "cf_debt_payoff" => {
            let r = parse::<crate::appendix::DebtParams>(req.params)
                .and_then(|p| crate::appendix::debt_payoff(&p));
            to_json(op, id, r, t0)
        }
        "cf_coverage" => {
            let r = parse::<crate::cashflow::coverage::Params>(req.params)
                .and_then(|p| crate::cashflow::coverage::run(&p, ctx));
            to_json(op, id, r, t0)
        }
        _ => error_bytes(
            Some(&req.op.chars().take(64).collect::<String>()),
            id,
            &EngineError::new("unknown_op", format!("operations: {}", OPS.join(", "))),
            t0,
        ),
    }
}
