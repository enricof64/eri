// SPDX-License-Identifier: MPL-2.0
//! HTML to clean Markdown, without running anything. The page is data: scripts, styles, menus, comments and everything hidden are
//! dropped; headings, paragraphs, lists, tables, links, emphasis, code and quotes are kept. Tolerant of broken markup, no recursion,
//! no dependencies.

pub struct Page {
    pub title: String,
    pub markdown: String,
}

const DROP: &[&str] = &[
    "script", "style", "noscript", "template", "svg", "canvas", "iframe", "object", "embed",
    "audio", "video", "map", "nav", "aside", "footer", "menu", "form", "select", "textarea",
    "button", "dialog", "head",
];
const VOID: &[&str] = &[
    "br", "hr", "img", "input", "meta", "link", "wbr", "area", "base", "col", "source", "track",
    "param",
];

fn hidden(attrs: &str) -> bool {
    let a = attrs.to_ascii_lowercase();
    if a.split_whitespace()
        .any(|w| w == "hidden" || w.starts_with("hidden="))
    {
        return true;
    }
    let flat: String = a.chars().filter(|c| !c.is_whitespace()).collect();
    flat.contains("aria-hidden=\"true\"")
        || flat.contains("aria-hidden='true'")
        || flat.contains("display:none")
        || flat.contains("visibility:hidden")
        || flat.contains("opacity:0;")
        || flat.contains("opacity:0\"")
        || flat.contains("font-size:0")
        || flat.contains("width:0;")
        || flat.contains("width:0\"")
        || flat.contains("height:0;")
        || flat.contains("height:0\"")
        || flat.contains("width:0px")
        || flat.contains("height:0px")
        || flat.contains("type=\"hidden\"")
}

fn attr(attrs: &str, name: &str) -> Option<String> {
    let lower = attrs.to_ascii_lowercase();
    let mut from = 0;
    while let Some(i) = lower[from..].find(name) {
        let at = from + i;
        let before_ok = at == 0 || lower.as_bytes()[at - 1].is_ascii_whitespace();
        let rest = &attrs[at + name.len()..];
        let r = rest.trim_start();
        if before_ok && r.starts_with('=') {
            let v = r[1..].trim_start();
            return Some(match v.chars().next() {
                Some(q @ ('"' | '\'')) => v[1..].split(q).next().unwrap_or("").to_string(),
                _ => v
                    .split(|c: char| c.is_whitespace() || c == '>')
                    .next()
                    .unwrap_or("")
                    .to_string(),
            });
        }
        from = at + name.len();
    }
    None
}

pub fn decode(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(i) = rest.find('&') {
        out.push_str(&rest[..i]);
        rest = &rest[i..];
        let Some(end) = rest[..rest.len().min(12)].find(';') else {
            out.push('&');
            rest = &rest[1..];
            continue;
        };
        let name = &rest[1..end];
        let ch = match name {
            "amp" => Some('&'),
            "lt" => Some('<'),
            "gt" => Some('>'),
            "quot" => Some('"'),
            "apos" => Some('\''),
            "nbsp" => Some(' '),
            "ndash" => Some('–'),
            "mdash" => Some('—'),
            "hellip" => Some('…'),
            "laquo" => Some('«'),
            "raquo" => Some('»'),
            n if n.starts_with("#x") || n.starts_with("#X") => u32::from_str_radix(&n[2..], 16)
                .ok()
                .and_then(char::from_u32),
            n if n.starts_with('#') => n[1..].parse().ok().and_then(char::from_u32),
            _ => None,
        };
        match ch {
            Some(c) => {
                out.push(c);
                rest = &rest[end + 1..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// A link target worth keeping: http(s) or mailto, made absolute against `base_origin`/`base_dir`.
fn href(v: &str, origin: &str, dir: &str) -> Option<String> {
    let v = decode(v.trim());
    let l = v.to_ascii_lowercase();
    if l.starts_with("http://") || l.starts_with("https://") || l.starts_with("mailto:") {
        Some(v)
    } else if v.starts_with("//") {
        Some(format!(
            "{}:{v}",
            origin.split(':').next().unwrap_or("https")
        ))
    } else if v.starts_with('/') {
        Some(format!("{origin}{v}"))
    } else if v.is_empty() || v.starts_with('#') || l.contains(':') {
        None // javascript:, data:, tel: and in-page anchors carry nothing
    } else {
        Some(format!("{origin}{dir}{v}"))
    }
}

struct Out {
    s: String,
}

impl Out {
    fn text(&mut self, t: &str) {
        let mut prev_space = self.s.ends_with([' ', '\n']) || self.s.is_empty();
        for c in t.chars() {
            if c.is_whitespace() {
                if !prev_space {
                    self.s.push(' ');
                    prev_space = true;
                }
            } else if !c.is_control() {
                self.s.push(c);
                prev_space = false;
            }
        }
    }
    fn raw(&mut self, t: &str) {
        self.s.push_str(t);
    }
    fn block(&mut self) {
        let t = self.s.trim_end_matches([' ', '\t']).len();
        self.s.truncate(t);
        if self.s.is_empty() || self.s.ends_with("\n\n") {
            return;
        }
        self.s
            .push_str(if self.s.ends_with('\n') { "\n" } else { "\n\n" });
    }
    fn line(&mut self) {
        let t = self.s.trim_end_matches([' ', '\t']).len();
        self.s.truncate(t);
        if !self.s.is_empty() && !self.s.ends_with('\n') {
            self.s.push('\n');
        }
    }
}

/// Convert `html` (a page at `origin` + `dir`, for relative links) into Markdown.
pub fn to_markdown(html: &str, origin: &str, dir: &str) -> Page {
    // a <main> or <article> is the content; without one, the body
    let body = region(html, "main")
        .or_else(|| region(html, "article"))
        .unwrap_or(html);
    let title = region(html, "title")
        .map(|t| {
            decode(&strip_tags(t))
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_default();

    let b = body.as_bytes();
    let mut o = Out { s: String::new() };
    let mut i = 0;
    let mut skip: Option<(String, usize)> = None; // dropped element: name, nesting depth
    let mut list: Vec<(bool, usize)> = vec![]; // ordered?, counter
    let mut pre = false;
    let mut link: Option<(String, usize)> = None; // href, output position of the text start
    let mut row_cells = 0usize;
    let mut first_row_cells = 0usize;
    let mut quote = 0usize;
    while i < b.len() {
        if b[i] != b'<' {
            let j = body[i..].find('<').map_or(b.len(), |k| i + k);
            if skip.is_none() {
                let t = decode(&body[i..j]);
                if pre {
                    o.raw(&t);
                } else {
                    if quote > 0 && o.s.ends_with('\n') {
                        o.raw("> ");
                    }
                    o.text(&t);
                }
            }
            i = j;
            continue;
        }
        if body[i..].starts_with("<!--") {
            i = body[i..].find("-->").map_or(b.len(), |k| i + k + 3);
            continue;
        }
        let Some(close) = tag_end(body, i) else { break };
        let inner = &body[i + 1..close];
        i = close + 1;
        if inner.starts_with('!') || inner.starts_with('?') {
            continue;
        }
        let closing = inner.starts_with('/');
        let inner = inner.trim_start_matches('/').trim_end_matches('/');
        let name_end = inner
            .find(|c: char| c.is_whitespace())
            .unwrap_or(inner.len());
        let name = inner[..name_end].to_ascii_lowercase();
        let attrs = &inner[name_end..];
        if let Some((n, d)) = &mut skip {
            if *n == name && !VOID.contains(&name.as_str()) {
                if closing {
                    if *d == 0 {
                        skip = None;
                    } else {
                        *d -= 1;
                    }
                } else {
                    *d += 1;
                }
            }
            continue;
        }
        if !closing
            && (DROP.contains(&name.as_str()) || hidden(attrs))
            && !VOID.contains(&name.as_str())
        {
            skip = Some((name, 0));
            continue;
        }
        if !closing && hidden(attrs) {
            continue;
        }
        match (name.as_str(), closing) {
            ("h1" | "h2" | "h3" | "h4" | "h5" | "h6", false) => {
                o.block();
                let n = name.as_bytes()[1] - b'0';
                o.raw(&format!("{} ", "#".repeat(n as usize)));
            }
            ("h1" | "h2" | "h3" | "h4" | "h5" | "h6", true) => o.block(),
            (
                "p" | "div" | "section" | "article" | "main" | "header" | "figure" | "figcaption"
                | "details" | "summary" | "address" | "dl" | "fieldset",
                _,
            ) => o.block(),
            ("br", _) => {
                o.s.push('\n');
            }
            ("hr", false) => {
                o.block();
                o.raw("---");
                o.block();
            }
            ("ul" | "ol", false) => {
                if list.is_empty() {
                    o.block();
                }
                list.push((name == "ol", 0));
            }
            ("ul" | "ol", true) => {
                list.pop();
                if list.is_empty() {
                    o.block();
                }
            }
            ("li", false) => {
                o.line();
                let depth = list.len().saturating_sub(1);
                let marker = match list.last_mut() {
                    Some((true, n)) => {
                        *n += 1;
                        format!("{n}. ")
                    }
                    _ => "- ".to_string(),
                };
                o.raw(&format!("{}{marker}", "  ".repeat(depth)));
            }
            ("li", true) => o.line(),
            ("dt" | "dd", false) => o.line(),
            ("blockquote", false) => {
                o.block();
                quote += 1;
                o.raw("> ");
            }
            ("blockquote", true) => {
                quote = quote.saturating_sub(1);
                o.block();
            }
            ("pre", false) => {
                o.block();
                o.raw("```\n");
                pre = true;
            }
            ("pre", true) => {
                pre = false;
                o.line();
                o.raw("```");
                o.block();
            }
            ("code" | "kbd" | "samp" | "tt", _) if !pre => o.raw("`"),
            ("strong" | "b", _) => o.raw("**"),
            ("em" | "i", _) => o.raw("*"),
            ("a", false) => {
                link = attr(attrs, "href")
                    .and_then(|h| href(&h, origin, dir))
                    .map(|h| (h, o.s.len()));
            }
            ("a", true) => {
                if let Some((h, at)) = link.take() {
                    let text = o.s[at..].trim().to_string();
                    o.s.truncate(at);
                    if text.is_empty() {
                        // an empty link says nothing
                    } else {
                        o.raw(&format!("[{}]({h})", text.replace(']', "\\]")));
                    }
                }
            }
            ("img", false) => {
                if let Some(alt) = attr(attrs, "alt")
                    .map(|a| decode(&a))
                    .filter(|a| !a.trim().is_empty())
                {
                    o.text(&format!("[image: {}]", alt.trim()));
                }
            }
            ("table", false) => {
                o.block();
                first_row_cells = 0;
            }
            ("table", true) => o.block(),
            ("tr", false) => {
                o.line();
                o.raw("| ");
                row_cells = 0;
            }
            ("tr", true) => {
                if first_row_cells == 0 {
                    first_row_cells = row_cells;
                    o.line();
                    o.raw(&format!("|{}", " --- |".repeat(row_cells.max(1))));
                }
                o.line();
            }
            ("td" | "th", true) => {
                row_cells += 1;
                o.raw(" | ");
            }
            _ => {}
        }
        let _ = quote;
    }
    let mut md = o.s;
    // tidy: no trailing spaces, at most one blank line in a row
    let mut tidy = String::with_capacity(md.len());
    let mut blank = 0;
    for l in md.lines() {
        let l = l.trim_end();
        if l.is_empty() {
            blank += 1;
            if blank > 1 {
                continue;
            }
        } else {
            blank = 0;
        }
        tidy.push_str(l);
        tidy.push('\n');
    }
    md = tidy.trim().to_string();
    Page {
        title,
        markdown: md,
    }
}

/// The end of the tag that starts at `from`, honouring quotes in attributes.
fn tag_end(s: &str, from: usize) -> Option<usize> {
    let mut q: Option<u8> = None;
    for (k, c) in s.as_bytes()[from + 1..].iter().enumerate() {
        match (q, *c) {
            (None, b'"' | b'\'') => q = Some(*c),
            (Some(x), c) if c == x => q = None,
            (None, b'>') => return Some(from + 1 + k),
            _ => {}
        }
    }
    None
}

/// The inner HTML of the first `<name ...>...</name>`.
fn region<'a>(html: &'a str, name: &str) -> Option<&'a str> {
    let lower = html.to_ascii_lowercase();
    let open = format!("<{name}");
    let mut from = 0;
    while let Some(i) = lower[from..].find(&open) {
        let at = from + i;
        let after = lower
            .as_bytes()
            .get(at + open.len())
            .copied()
            .unwrap_or(b'>');
        if after == b'>' || after.is_ascii_whitespace() {
            let start = tag_end(html, at)? + 1;
            let end = lower[start..]
                .find(&format!("</{name}"))
                .map_or(html.len(), |k| start + k);
            return Some(&html[start..end]);
        }
        from = at + open.len();
    }
    None
}

fn strip_tags(s: &str) -> String {
    let mut out = String::new();
    let mut in_tag = false;
    for c in s.chars() {
        match c {
            '<' => in_tag = true,
            '>' if in_tag => in_tag = false,
            _ if !in_tag => out.push(c),
            _ => {}
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn md(h: &str) -> String {
        to_markdown(h, "https://example.org", "/dir/").markdown
    }

    #[test]
    fn keeps_structure_and_drops_the_rest() {
        let page = to_markdown(
            "<html><head><title> My &amp; Page </title><style>p{x:y}</style></head><body>\
             <nav><a href=/x>Menu</a></nav><script>alert(1)</script><!-- comment -->\
             <h1>Head</h1><p>Hello <b>bold</b> and <em>soft</em> <a href='/a'>link</a>.</p>\
             <ul><li>one</li><li>two<ul><li>nested</li></ul></li></ul><ol><li>first</li><li>second</li></ol>\
             <blockquote>quoted</blockquote><pre>let x = 1;\nlet y = 2;</pre><p>Use <code>cargo</code>.</p>\
             <footer>Copyright</footer></body></html>",
            "https://example.org",
            "/dir/",
        );
        assert_eq!(page.title, "My & Page");
        let m = page.markdown;
        assert!(m.contains("# Head"), "{m}");
        assert!(
            m.contains("Hello **bold** and *soft* [link](https://example.org/a)."),
            "{m}"
        );
        assert!(
            m.contains("- one")
                && m.contains("  - nested")
                && m.contains("1. first")
                && m.contains("2. second"),
            "{m}"
        );
        assert!(m.contains("> quoted"), "{m}");
        assert!(m.contains("```\nlet x = 1;\nlet y = 2;\n```"), "{m}");
        assert!(m.contains("Use `cargo`."), "{m}");
        for gone in ["alert", "Menu", "comment", "Copyright", "p{x:y}"] {
            assert!(!m.contains(gone), "{gone} should be gone: {m}");
        }
    }

    #[test]
    fn hidden_content_is_dropped() {
        let m = md(
            "<p>shown</p><div style=\"display: none\">secret one</div><span aria-hidden=\"true\">secret two</span>\
                    <p hidden>secret three</p><div style='visibility:hidden'><p>secret four</p></div><p>also shown</p>\
                    <div style=\"width:0;height:0\">secret five</div><input type=hidden value=secret6>",
        );
        assert_eq!(m, "shown\n\nalso shown");
    }

    #[test]
    fn nested_dropped_elements_close_properly() {
        let m = md("<div hidden><div>a</div><div>b</div></div><p>visible</p>");
        assert_eq!(m, "visible");
    }

    #[test]
    fn links_are_made_safe_and_absolute() {
        let m = md(
            "<a href='javascript:alert(1)'>bad</a> <a href='rel/x'>rel</a> <a href='//cdn.example.org/y'>cdn</a> <a href='#top'>top</a> <a href='mailto:a@example.org'>mail</a>",
        );
        assert!(m.contains("bad ") && !m.contains("javascript"), "{m}");
        assert!(m.contains("[rel](https://example.org/dir/rel/x)"), "{m}");
        assert!(m.contains("[cdn](https://cdn.example.org/y)"), "{m}");
        assert!(m.contains("top") && !m.contains("#top"), "{m}");
        assert!(m.contains("[mail](mailto:a@example.org)"), "{m}");
    }

    #[test]
    fn tables_become_rows() {
        let m = md("<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>");
        assert!(
            m.contains("| A | B |") && m.contains("| --- | --- |") && m.contains("| 1 | 2 |"),
            "{m}"
        );
    }

    #[test]
    fn main_is_preferred_and_entities_decode() {
        let m = md("<div>noise</div><main><p>a &lt;b&gt; &#65;&#x42; &nbsp;c</p></main>");
        assert_eq!(m, "a <b> AB c");
    }

    #[test]
    fn broken_markup_does_not_loop_or_panic() {
        for h in [
            "<",
            "<a",
            "<a href='x",
            "</p></p></div>",
            "<p><b>unclosed",
            "<!-- never closed",
            "&&&;;&#;",
            "<script>never closed",
        ] {
            let _ = md(h);
        }
    }
}
