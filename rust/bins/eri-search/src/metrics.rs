// SPDX-License-Identifier: MPL-2.0
//! Prometheus text, built by hand: counters and gauges keyed by name and labels. Labels are provider, consumer (a token's name, as the
//! operator chose it), result kinds: never a query, never a key.

use std::collections::BTreeMap;
use std::sync::Mutex;

#[derive(Default)]
pub struct Metrics {
    inner: Mutex<BTreeMap<String, (&'static str, f64)>>,
}

fn label(v: &str) -> String {
    v.chars()
        .take(64)
        .map(|c| {
            if c == '"' || c == '\\' || c.is_control() {
                '_'
            } else {
                c
            }
        })
        .collect()
}

fn series(name: &str, labels: &[(&str, &str)]) -> String {
    if labels.is_empty() {
        return name.to_string();
    }
    let l: Vec<String> = labels
        .iter()
        .map(|(k, v)| format!("{k}=\"{}\"", label(v)))
        .collect();
    format!("{name}{{{}}}", l.join(","))
}

impl Metrics {
    pub fn inc(&self, name: &str, labels: &[(&str, &str)]) {
        self.add(name, labels, 1.0);
    }

    pub fn add(&self, name: &str, labels: &[(&str, &str)], by: f64) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.entry(series(name, labels)).or_insert(("counter", 0.0)).1 += by;
    }

    pub fn set(&self, name: &str, labels: &[(&str, &str)], v: f64) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.insert(series(name, labels), ("gauge", v));
    }

    pub fn get(&self, name: &str, labels: &[(&str, &str)]) -> f64 {
        let g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.get(&series(name, labels)).map(|x| x.1).unwrap_or(0.0)
    }

    pub fn render(&self) -> String {
        let g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        let mut out = String::new();
        let mut last = "";
        for (k, (ty, v)) in g.iter() {
            let name = k.split('{').next().unwrap_or(k);
            if name != last {
                out.push_str(&format!("# TYPE {name} {ty}\n"));
                last = name;
            }
            out.push_str(&format!("{k} {v}\n"));
        }
        out
    }
}
