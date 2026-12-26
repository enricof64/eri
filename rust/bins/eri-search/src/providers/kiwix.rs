// SPDX-License-Identifier: MPL-2.0
use super::*;

/// An offline library served by `kiwix-serve` on this host (an encyclopedia, documentation sets). It is searched by full text in ONE
/// book, named by the provider's `content` setting. Free, no key, no quota: it leads for lookup-type queries, and the next provider is
/// asked only when it has no good hit.
pub struct Kiwix;

fn unescape(s: &str) -> String {
    s.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&amp;", "&")
}

/// The text between `<tag>` and `</tag>` inside `s`.
fn between<'a>(s: &'a str, tag: &str) -> &'a str {
    let (open, close) = (format!("<{tag}>"), format!("</{tag}>"));
    s.find(&open)
        .and_then(|i| {
            let rest = &s[i + open.len()..];
            rest.find(&close).map(|j| &rest[..j])
        })
        .unwrap_or("")
}

fn plain(s: &str) -> String {
    // the description carries `<b>` marks, unescaped; drop every tag, then decode entities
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
    unescape(&out)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

const STOP: &[&str] = &[
    "the", "a", "an", "of", "is", "are", "was", "were", "who", "what", "how", "in", "on", "and",
    "or", "to", "for", "il", "lo", "la", "le", "gli", "un", "una", "di", "del", "della", "che",
    "chi", "cos", "come", "et", "de", "du", "des", "qui", "que", "est", "les",
];

/// Words of a text that carry meaning: lowercase letters and digits, no stop words, at least 3 characters.
pub(crate) fn content_words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| w.chars().count() >= 3 && !STOP.contains(w))
        .map(str::to_string)
        .collect()
}

impl Adapter for Kiwix {
    fn name(&self) -> &'static str {
        "kiwix"
    }
    fn key_env(&self) -> Option<&'static str> {
        None
    }
    fn default_base(&self) -> &'static str {
        ""
    }
    fn default_class(&self) -> Class {
        Class::Local
    }
    fn request(&self, _key: Option<&str>, opt: &str, q: &Query) -> HttpReq {
        HttpReq {
            method: "GET",
            path: format!(
                "/search?pattern={}&format=xml&pageLength={}&content={}",
                enc(&q.text),
                count(q),
                enc(opt)
            ),
            headers: vec![("Accept", "application/xml".into())],
            body: None,
        }
    }
    fn parse(&self, status: u16, body: &[u8], q: &Query) -> Result<ProviderOut, ErrorKind> {
        if status >= 400 {
            return Err(classify(status));
        }
        let text = String::from_utf8_lossy(body);
        if !text.contains("<rss") {
            return Err(ErrorKind::Unavailable);
        }
        let hits: Vec<Hit> = text
            .split("<item>")
            .skip(1)
            .filter_map(|it| it.split("</item>").next())
            .map(|it| Hit {
                title: plain(between(it, "title")).chars().take(300).collect(),
                // relative to the library: the engine prefixes the provider's public URL
                url: unescape(between(it, "link")).trim().to_string(),
                content: plain(between(it, "description"))
                    .chars()
                    .take(400)
                    .collect(),
                engine: "kiwix".into(),
            })
            .filter(|h| !h.url.is_empty())
            .take(count(q))
            .collect();
        // a good hit: the top result's title shares a meaningful word with the query
        let want = content_words(&q.text);
        let confident = hits.first().is_some_and(|h| {
            let t = content_words(&h.title);
            want.iter().any(|w| t.contains(w))
        });
        Ok(ProviderOut {
            hits,
            confident: Some(confident),
            ..Default::default()
        })
    }
}
