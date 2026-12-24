// SPDX-License-Identifier: MPL-2.0
//! ERI Search: a web-search gateway. Consumers call one endpoint (SearXNG-compatible, or the typed `/v1/search`); the gateway picks a
//! provider, keeps the free tiers inside their caps and answers repeated questions from a cache. No query text is ever logged.

pub mod admin;
pub mod app;
pub mod cache;
pub mod clients;
pub mod compat;
pub mod config;
pub mod engine;
pub mod fetch;
pub mod html;
pub mod http;
pub mod limits;
pub mod liveconfig;
pub mod metrics;
pub mod providers;
pub mod routing;
pub mod server;
pub mod ssrf;
pub mod store;
pub mod time;
