// SPDX-License-Identifier: MPL-2.0
//! The XML of WebDAV and CardDAV: reading the bodies of PROPFIND and REPORT, writing 207 multistatus.

use quick_xml::NsReader;
use quick_xml::events::Event;
use quick_xml::name::ResolveResult;

pub const DAV: &str = "DAV:";
pub const CARD: &str = "urn:ietf:params:xml:ns:carddav";
pub const CS: &str = "http://calendarserver.org/ns/";
pub const CAL: &str = "urn:ietf:params:xml:ns:caldav";
pub const APPLE: &str = "http://apple.com/ns/ical/";

/// Element text: `&` `<` `>` only (a quote in an etag stays a quote).
pub fn esc_text(s: &str) -> String {
    esc(s).replace("&quot;", "\"")
}

pub fn esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '&' => o.push_str("&amp;"),
            '<' => o.push_str("&lt;"),
            '>' => o.push_str("&gt;"),
            '"' => o.push_str("&quot;"),
            c if (c as u32) < 0x20 && c != '\n' && c != '\t' && c != '\r' => {}
            c => o.push(c),
        }
    }
    o
}

#[derive(Debug, Clone, Default)]
pub struct TextMatch {
    pub value: String,
    pub match_type: String,
    pub negate: bool,
}

#[derive(Debug, Clone, Default)]
pub struct PropFilter {
    pub name: String,
    pub any_of: bool,
    pub not_defined: bool,
    pub texts: Vec<TextMatch>,
}

#[derive(Debug, Clone, Default)]
pub struct Filter {
    pub any_of: bool,
    pub props: Vec<PropFilter>,
}

#[derive(Debug, Clone, Default)]
pub struct Req {
    /// local name of the root element (`propfind`, `sync-collection`, `addressbook-query`, ...)
    pub root: String,
    pub props: Vec<(String, String)>,
    pub allprop: bool,
    pub propname: bool,
    pub hrefs: Vec<String>,
    pub sync_token: Option<String>,
    pub sync_level: Option<String>,
    pub nresults: Option<usize>,
    /// `address-data` was asked for, with the `version` attribute if any
    pub address_data: Option<Option<String>>,
    pub filter: Option<Filter>,
    /// CalDAV: the names of the nested `comp-filter`s (`VCALENDAR`, `VEVENT`)
    pub comp_names: Vec<String>,
    /// CalDAV: `time-range` start and end as written (UTC date-times)
    pub time_range: Option<(String, String)>,
    /// CalDAV: `calendar-data` was asked for
    pub calendar_data: bool,
    /// `<D:set><D:prop>` values of a PROPPATCH / MKCALENDAR: (local name, text)
    pub set_values: Vec<(String, String)>,
    /// every property a `PROPPATCH` names, in document order: `(namespace, local name, is a removal, text value)`
    pub prop_ops: Vec<(String, String, bool, String)>,
    /// the `comp name=` of a `supported-calendar-component-set`
    pub comps: Vec<String>,
}

fn ns_of(r: &ResolveResult<'_>) -> String {
    match r {
        ResolveResult::Bound(n) => n.as_ref().to_owned(),
        _ => String::new(),
    }
}

#[derive(Default)]
struct P {
    req: Req,
    stack: Vec<(String, String)>,
    text: String,
    cur_pf: Option<PropFilter>,
    cur_tm: Option<TextMatch>,
    in_filter: bool,
}

impl P {
    fn open(&mut self, ns: String, local: String, attrs: &[(String, String)]) {
        let attr = |k: &str| attrs.iter().find(|(n, _)| n == k).map(|(_, v)| v.clone());
        if self.stack.is_empty() {
            self.req.root = local.clone();
        }
        let parent = self.stack.last().cloned().unwrap_or_default();
        if parent.0 == DAV && parent.1 == "prop" && !self.in_filter {
            self.req.props.push((ns.clone(), local.clone()));
        }
        // a property of a `<D:set>` or `<D:remove>` (PROPPATCH): kept even when empty, so a refusal can name it
        if parent.0 == DAV && parent.1 == "prop" && !self.in_filter {
            let remove = self.stack.iter().any(|(n, l)| n == DAV && l == "remove");
            if remove || self.stack.iter().any(|(n, l)| n == DAV && l == "set") {
                self.req
                    .prop_ops
                    .push((ns.clone(), local.clone(), remove, String::new()));
            }
        }
        match (ns.as_str(), local.as_str()) {
            (CAL, "calendar-data") if !self.in_filter => self.req.calendar_data = true,
            (CAL, "comp-filter") => {
                self.in_filter = true;
                if self.req.filter.is_none() {
                    self.req.filter = Some(Filter {
                        any_of: false,
                        props: vec![],
                    });
                }
                if let Some(n) = attr("name") {
                    self.req.comp_names.push(n.to_ascii_uppercase());
                }
            }
            // a time-range under a prop-filter (the COMPLETED of a task, say) is not the component's range: ignored, which answers
            // with more, never with less
            (CAL, "time-range") if parent.1 != "prop-filter" => {
                self.req.time_range = Some((
                    attr("start").unwrap_or_default(),
                    attr("end").unwrap_or_default(),
                ))
            }
            (CAL, "comp")
                if self
                    .stack
                    .iter()
                    .any(|(_, l)| l == "supported-calendar-component-set") =>
            {
                if let Some(n) = attr("name") {
                    self.req.comps.push(n.to_ascii_uppercase());
                }
            }
            (DAV, "allprop") => self.req.allprop = true,
            (DAV, "propname") => self.req.propname = true,
            (CARD, "address-data")
                if !self.in_filter && self.stack.iter().any(|(_, l)| l == "prop") =>
            {
                self.req.address_data = Some(attr("version"))
            }
            (CARD, "filter") => {
                self.in_filter = true;
                self.req.filter = Some(Filter {
                    any_of: attr("test").as_deref() != Some("allof"),
                    props: vec![],
                });
            }
            (CARD | CAL, "prop-filter") => {
                self.cur_pf = Some(PropFilter {
                    name: attr("name").unwrap_or_default().to_ascii_uppercase(),
                    any_of: attr("test").as_deref() != Some("allof"),
                    ..PropFilter::default()
                })
            }
            (CARD | CAL, "is-not-defined") => {
                if let Some(p) = self.cur_pf.as_mut() {
                    p.not_defined = true;
                }
            }
            (CARD | CAL, "text-match") => {
                self.cur_tm = Some(TextMatch {
                    value: String::new(),
                    match_type: attr("match-type").unwrap_or_else(|| "contains".into()),
                    negate: attr("negate-condition").as_deref() == Some("yes"),
                })
            }
            _ => {}
        }
        self.text.clear();
    }

    fn close(&mut self, ns: &str, local: &str) {
        let t = std::mem::take(&mut self.text);
        if self
            .stack
            .last()
            .is_some_and(|(n, l)| n == DAV && l == "prop")
            && let Some(op) = self.req.prop_ops.last_mut()
            && op.0 == ns
            && op.1 == local
            && !op.2
            && op.3.is_empty()
        {
            op.3 = t.trim().to_string();
        }
        // the value of a property inside `<D:set><D:prop>`
        if self
            .stack
            .last()
            .is_some_and(|(n, l)| n == DAV && l == "prop")
            && self.stack.iter().any(|(n, l)| n == DAV && l == "set")
            && !t.trim().is_empty()
        {
            self.req
                .set_values
                .push((local.to_string(), t.trim().to_string()));
        }
        match (ns, local) {
            (DAV, "href") => self.req.hrefs.push(t.trim().to_string()),
            (DAV, "sync-token") => self.req.sync_token = Some(t.trim().to_string()),
            (DAV, "sync-level") => self.req.sync_level = Some(t.trim().to_string()),
            (DAV, "nresults") | (CARD, "nresults") => self.req.nresults = t.trim().parse().ok(),
            (CARD | CAL, "text-match") => {
                if let (Some(mut tm), Some(p)) = (self.cur_tm.take(), self.cur_pf.as_mut()) {
                    tm.value = t;
                    p.texts.push(tm);
                }
            }
            (CARD | CAL, "prop-filter") => {
                if let (Some(p), Some(f)) = (self.cur_pf.take(), self.req.filter.as_mut()) {
                    f.props.push(p);
                }
            }
            (CARD | CAL, "filter") => self.in_filter = false,
            _ => {}
        }
    }
}

fn attrs_of(e: &quick_xml::events::BytesStart<'_>) -> Vec<(String, String)> {
    e.attributes()
        .flatten()
        .map(|a| {
            (
                a.key.local_name().as_ref().to_owned(),
                quick_xml::escape::unescape(&a.value)
                    .map_or_else(|_| a.value.to_string(), |c| c.into_owned()),
            )
        })
        .collect()
}

/// Read a request body. An empty body is an empty request (a PROPFIND without a body means `allprop`).
#[allow(clippy::result_unit_err)] // the only failure is "not well-formed"; the handler answers 400
pub fn parse(body: &[u8]) -> Result<Req, ()> {
    if body.iter().all(u8::is_ascii_whitespace) {
        return Ok(Req::default());
    }
    let mut r = NsReader::from_reader(body);
    r.config_mut().trim_text(true);
    let mut p = P::default();
    loop {
        let (res, ev) = r.read_resolved_event().map_err(|_| ())?;
        match ev {
            Event::Start(e) => {
                let (ns, local) = (ns_of(&res), e.local_name().as_ref().to_owned());
                p.open(ns.clone(), local.clone(), &attrs_of(&e));
                p.stack.push((ns, local));
            }
            Event::Empty(e) => {
                let (ns, local) = (ns_of(&res), e.local_name().as_ref().to_owned());
                p.open(ns.clone(), local.clone(), &attrs_of(&e));
                p.close(&ns, &local);
            }
            Event::Text(t) => p.text.push_str(&t),
            Event::CData(t) => p.text.push_str(&t),
            // no DTD is accepted, so no entity can have been defined: only the five predefined ones and character references
            Event::DocType(_) => return Err(()),
            Event::GeneralRef(r) => match &*r {
                "lt" => p.text.push('<'),
                "gt" => p.text.push('>'),
                "amp" => p.text.push('&'),
                "apos" => p.text.push('\''),
                "quot" => p.text.push('"'),
                _ => {
                    if let Ok(Some(c)) = r.resolve_char_ref() {
                        p.text.push(c);
                    }
                }
            },
            Event::End(_) => {
                if let Some((ns, local)) = p.stack.pop() {
                    p.close(&ns, &local);
                }
            }
            Event::Eof => break,
            _ => {}
        }
    }
    Ok(p.req)
}

// ── writing ──────────────────────────────────────────────────────────────────────

pub const HEAD: &str = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n";
pub const NS_DECL: &str = "xmlns:D=\"DAV:\" xmlns:C=\"urn:ietf:params:xml:ns:carddav\" xmlns:CS=\"http://calendarserver.org/ns/\" xmlns:CAL=\"urn:ietf:params:xml:ns:caldav\" xmlns:A=\"http://apple.com/ns/ical/\"";

/// One `<D:response>` with its property groups (status line, property xml) or a bare status.
pub struct Response {
    pub href: String,
    pub groups: Vec<(u16, Vec<String>)>,
    pub status: Option<u16>,
    pub error: Option<String>,
}

pub fn status_line(code: u16) -> &'static str {
    match code {
        200 => "HTTP/1.1 200 OK",
        403 => "HTTP/1.1 403 Forbidden",
        404 => "HTTP/1.1 404 Not Found",
        409 => "HTTP/1.1 409 Conflict",
        424 => "HTTP/1.1 424 Failed Dependency",
        507 => "HTTP/1.1 507 Insufficient Storage",
        _ => "HTTP/1.1 500 Internal Server Error",
    }
}

pub fn multistatus(responses: &[Response], sync_token: Option<&str>) -> String {
    let mut o = String::with_capacity(2048);
    o.push_str(HEAD);
    o.push_str(&format!("<D:multistatus {NS_DECL}>\n"));
    for r in responses {
        o.push_str(&format!("<D:response><D:href>{}</D:href>", esc(&r.href)));
        for (code, props) in &r.groups {
            o.push_str(&format!(
                "<D:propstat><D:prop>{}</D:prop><D:status>{}</D:status></D:propstat>",
                props.concat(),
                status_line(*code)
            ));
        }
        if let Some(s) = r.status {
            o.push_str(&format!("<D:status>{}</D:status>", status_line(s)));
        }
        if let Some(e) = &r.error {
            o.push_str(&format!("<D:error>{e}</D:error>"));
        }
        o.push_str("</D:response>\n");
    }
    if let Some(t) = sync_token {
        o.push_str(&format!("<D:sync-token>{}</D:sync-token>\n", esc(t)));
    }
    o.push_str("</D:multistatus>\n");
    o
}

pub fn error_body(inner: &str) -> String {
    format!("{HEAD}<D:error {NS_DECL}>{inner}</D:error>\n")
}
