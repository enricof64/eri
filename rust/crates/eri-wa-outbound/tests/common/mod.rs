// SPDX-License-Identifier: MPL-2.0
//! Shared fixtures. Every name, id and number is invented; the fake bridge never touches a network.
#![allow(dead_code)]
use eri_wa_outbound::audit::MemAudit;
use eri_wa_outbound::bridge::FakeBridge;
use eri_wa_outbound::engine::{Actor, Engine, ProposeReq};
use eri_wa_outbound::policy::{Mode, Policy};
use eri_wa_outbound::recipient::{ContactBook, Kind};
use eri_wa_outbound::rules::Who;
use std::sync::Arc;

pub const NOW: i64 = 1_800_000_000;
pub const NOON: u16 = 12 * 60;

pub fn policy(mode: Mode) -> Policy {
    let mut p = Policy {
        mode,
        setting_on: true,
        ..Policy::default()
    };
    p.opted_in.insert("pers-a".into());
    p
}

pub fn book() -> ContactBook {
    let mut b = ContactBook::default();
    b.insert(1, Kind::Person, &["+33 6 00 00 00 01"], "33");
    b.insert(
        2,
        Kind::Person,
        &["+33 6 00 00 00 02", "+33 6 00 00 00 03"],
        "33",
    );
    b.insert(3, Kind::Group, &["+33 6 00 00 00 04"], "33");
    b.insert(4, Kind::Person, &[], "33");
    b
}

pub fn person(id: &str) -> Actor {
    Actor {
        person: id.into(),
        who: Who::Person,
    }
}
pub fn agent(id: &str) -> Actor {
    Actor {
        person: id.into(),
        who: Who::Other,
    }
}

pub fn req(key: &str, contact: i64, text: &str) -> ProposeReq {
    ProposeReq {
        key: key.into(),
        contact_id: contact,
        phone: None,
        text: text.into(),
    }
}

pub struct Rig {
    pub engine: Engine,
    pub bridge: Arc<FakeBridge>,
    pub audit: Arc<MemAudit>,
}

pub fn rig(policy: Policy, revocable: bool) -> Rig {
    let bridge = Arc::new(FakeBridge::new(revocable));
    let audit = Arc::new(MemAudit::default());
    let engine = Engine::new(policy, bridge.clone(), audit.clone());
    Rig {
        engine,
        bridge,
        audit,
    }
}
