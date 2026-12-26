// SPDX-License-Identifier: MPL-2.0
//! (A copy of the reader of `eri-pim-import`, which this pure crate must not depend on.) A WebDAV `multistatus` reader, namespace-agnostic (local names only). Total on hostile input: it returns `Err(())` on a
//! document that is not well formed or declares a DTD, and bounds what it keeps.

use quick_xml::Reader;
use quick_xml::events::Event;

#[derive(Debug, Clone, Default)]
pub struct Prop {
    pub name: String,
    /// text directly inside the property (`getetag`, `address-data`, `displayname`...)
    pub text: String,
    /// `<href>` texts inside the property (`current-user-principal`, `calendar-home-set`)
    pub hrefs: Vec<String>,
    /// descendants: local name and attributes (`resourcetype` children, `comp name="VEVENT"`)
    pub children: Vec<(String, Vec<(String, String)>)>,
}

impl Prop {
    pub fn has_child(&self, name: &str) -> bool {
        self.children.iter().any(|(n, _)| n == name)
    }
}

#[derive(Debug, Clone, Default)]
pub struct Resp {
    pub href: String,
    /// properties of the propstats that answered 2xx
    pub props: Vec<Prop>,
    /// the status of a response without propstat (404 for a removed resource in sync)
    pub status: Option<u16>,
}

impl Resp {
    pub fn prop(&self, name: &str) -> Option<&Prop> {
        self.props.iter().find(|p| p.name == name)
    }
}

const MAX_RESPONSES: usize = 50_000;
const MAX_TEXT: usize = 4 << 20;

fn status_code(s: &str) -> Option<u16> {
    s.split_whitespace().nth(1).and_then(|c| c.parse().ok())
}

#[allow(clippy::result_unit_err)]
pub fn parse(body: &[u8]) -> Result<Vec<Resp>, ()> {
    parse_with_token(body).map(|(r, _)| r)
}

/// The responses and the `sync-token` of a `sync-collection` answer (a child of the multistatus itself).
#[allow(clippy::result_unit_err)]
pub fn parse_with_token(body: &[u8]) -> Result<(Vec<Resp>, Option<String>), ()> {
    let mut token: Option<String> = None;
    let mut r = Reader::from_reader(body);
    // NOT trimmed: the bytes of an address-data / calendar-data property are the resource, trailing line break included
    r.config_mut().trim_text(false);
    r.config_mut().expand_empty_elements = true;
    let mut out: Vec<Resp> = vec![];
    let mut stack: Vec<String> = vec![];
    let mut cur: Option<Resp> = None;
    let mut stat_props: Vec<Prop> = vec![];
    let mut prop: Option<Prop> = None;
    let mut ps_status: Option<u16> = None;
    let mut text = String::new();
    loop {
        match r.read_event().map_err(|_| ())? {
            Event::DocType(_) => return Err(()),
            Event::Start(e) => {
                let local = e.local_name().as_ref().to_owned();
                let attrs: Vec<(String, String)> = e
                    .attributes()
                    .flatten()
                    .map(|a| {
                        (
                            a.key.local_name().as_ref().to_owned(),
                            quick_xml::escape::unescape(&a.value)
                                .map_or_else(|_| a.value.to_string(), |c| c.into_owned()),
                        )
                    })
                    .collect();
                text.clear();
                match (stack.last().map(String::as_str), local.as_str()) {
                    (_, "response") => cur = Some(Resp::default()),
                    (_, "propstat") => {
                        stat_props.clear();
                        ps_status = None;
                    }
                    (Some("prop"), _) => {
                        prop = Some(Prop {
                            name: local.clone(),
                            ..Default::default()
                        });
                    }
                    _ => {
                        if let Some(p) = prop.as_mut() {
                            p.children.push((local.clone(), attrs));
                        }
                    }
                }
                stack.push(local);
            }
            Event::Text(t) => {
                if text.len() < MAX_TEXT {
                    text.push_str(&t);
                }
            }
            Event::CData(t) => {
                if text.len() < MAX_TEXT {
                    text.push_str(&t);
                }
            }
            Event::GeneralRef(g) => match &*g {
                "lt" => text.push('<'),
                "gt" => text.push('>'),
                "amp" => text.push('&'),
                "apos" => text.push('\''),
                "quot" => text.push('"'),
                _ => {
                    if let Ok(Some(c)) = g.resolve_char_ref() {
                        text.push(c);
                    }
                }
            },
            Event::End(_) => {
                let Some(local) = stack.pop() else {
                    return Err(());
                };
                let parent = stack.last().map(String::as_str);
                match (parent, local.as_str()) {
                    (Some("multistatus"), "sync-token") => token = Some(text.trim().to_string()),
                    (_, "response") => {
                        if let Some(c) = cur.take() {
                            if out.len() >= MAX_RESPONSES {
                                return Err(());
                            }
                            out.push(c);
                        }
                    }
                    (Some("response"), "href") => {
                        if let Some(c) = cur.as_mut() {
                            c.href = text.trim().to_string();
                        }
                    }
                    (Some("response"), "status") => {
                        if let Some(c) = cur.as_mut() {
                            c.status = status_code(&text);
                        }
                    }
                    (Some("propstat"), "status") => ps_status = status_code(&text),
                    (_, "propstat") => {
                        if ps_status.is_none_or(|s| (200..300).contains(&s))
                            && let Some(c) = cur.as_mut()
                        {
                            c.props.append(&mut stat_props);
                        }
                        stat_props.clear();
                    }
                    (Some("prop"), _) => {
                        if let Some(mut p) = prop.take() {
                            if p.text.is_empty() {
                                p.text = if matches!(
                                    p.name.as_str(),
                                    "address-data" | "calendar-data"
                                ) {
                                    text.clone()
                                } else {
                                    text.trim().to_string()
                                };
                            }
                            stat_props.push(p);
                        }
                    }
                    (_, "href") if prop.is_some() => {
                        if let Some(p) = prop.as_mut() {
                            p.hrefs.push(text.trim().to_string());
                        }
                    }
                    _ => {}
                }
                text.clear();
            }
            Event::Eof => break,
            _ => {}
        }
    }
    Ok((out, token))
}
