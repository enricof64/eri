// SPDX-License-Identifier: MPL-2.0
//! The pages: plain HTML built here, escaped, with no script and nothing loaded from another origin. English, Italian and French,
//! chosen by `Accept-Language`.

use eri_share_core::manifest::Manifest;
use eri_share_core::{ids, names};

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Lang {
    En,
    It,
    Fr,
}

impl Lang {
    /// The best supported language of an `Accept-Language` header: highest `q` first (ties: the order written), `q=0` means "not this one",
    /// a tag counts by its primary subtag (`fr-CA` is French), anything else (and `*`) falls back to English.
    pub fn from_header(h: Option<&str>) -> Lang {
        let mut best: Option<(u32, Lang)> = None;
        for part in h.unwrap_or("").split(',').take(32) {
            let mut it = part.split(';');
            let tag = it.next().unwrap_or("").trim().to_ascii_lowercase();
            let q = it
                .filter_map(|p| p.trim().strip_prefix("q="))
                .find_map(|v| v.trim().parse::<f32>().ok())
                .unwrap_or(1.0);
            let w = (q.clamp(0.0, 1.0) * 1000.0) as u32;
            let primary = tag.split('-').next().unwrap_or("");
            let l = match primary {
                "it" => Lang::It,
                "fr" => Lang::Fr,
                "en" => Lang::En,
                _ => continue,
            };
            if w > 0 && best.is_none_or(|(bw, _)| w > bw) {
                best = Some((w, l));
            }
        }
        best.map_or(Lang::En, |(_, l)| l)
    }
    fn code(self) -> &'static str {
        match self {
            Lang::En => "en",
            Lang::It => "it",
            Lang::Fr => "fr",
        }
    }
}

struct T {
    title_pw: &'static str,
    sub_pw: &'static str,
    label: &'static str,
    open: &'static str,
    wrong: &'static str,
    slow: &'static str,
    busy: &'static str,
    fine: &'static str,
    files: &'static str,
    zip: &'static str,
    download: &'static str,
    available: &'static str,
    left: &'static str,
    soon: &'static str,
    legal: &'static str,
    legal_title: &'static str,
    legal_body: &'static str,
    abuse: &'static str,
    home_sub: &'static str,
    footer: &'static str,
    unscanned: &'static str,
    unscanned_file: &'static str,
    report: &'static str,
    report_ref: &'static str,
    locked: &'static str,
    back: &'static str,
}

const EN: T = T {
    title_pw: "Files shared with you",
    sub_pw: "Enter the password you were given to open them.",
    label: "Password",
    open: "Open",
    wrong: "The link or the password is not valid, or the link has expired.",
    slow: "Too many attempts. Please wait a moment before trying again.",
    busy: "The service is busy. Please try again in a minute.",
    fine: "The password was sent to you separately from the link. If you do not have it, ask the person who sent you the link.",
    files: "Files",
    zip: "Download all as ZIP",
    download: "Download",
    available: "Available until",
    left: "left",
    soon: "expires soon",
    legal: "Legal and abuse",
    legal_title: "About this service",
    legal_body: "This page delivers files that a person chose to share with you. The files are not published: they can be opened only with the link and the password, and only until the date shown. Nothing here is indexed by search engines.",
    abuse: "To report abuse or ask for a link to be removed, write to",
    home_sub: "Private file delivery. If someone sent you a link, open it from your message.",
    footer: "Sent with ERI Share",
    unscanned: "Some of these files could not be checked for malware (they are marked below). Open them only if you trust the sender.",
    unscanned_file: "not scanned",
    report: "Report this link",
    report_ref: "Link being reported:",
    locked: "Too many wrong passwords from this connection. Please try again later.",
    back: "Back",
};
const IT: T = T {
    title_pw: "File condivisi con te",
    sub_pw: "Inserisci la password che ti è stata data per aprirli.",
    label: "Password",
    open: "Apri",
    wrong: "Il link o la password non sono validi, oppure il link è scaduto.",
    slow: "Troppi tentativi. Aspetta un momento prima di riprovare.",
    busy: "Il servizio è occupato. Riprova tra un minuto.",
    fine: "La password ti è stata inviata separatamente dal link. Se non ce l'hai, chiedila a chi ti ha mandato il link.",
    files: "File",
    zip: "Scarica tutto in ZIP",
    download: "Scarica",
    available: "Disponibile fino al",
    left: "rimasti",
    soon: "scade presto",
    legal: "Note legali e segnalazioni",
    legal_title: "Informazioni sul servizio",
    legal_body: "Questa pagina consegna file che una persona ha scelto di condividere con te. I file non sono pubblici: si aprono solo con il link e la password, e solo fino alla data indicata. Nulla qui è indicizzato dai motori di ricerca.",
    abuse: "Per segnalare un abuso o chiedere la rimozione di un link, scrivi a",
    home_sub: "Consegna privata di file. Se qualcuno ti ha mandato un link, aprilo dal messaggio.",
    footer: "Inviato con ERI Share",
    unscanned: "Alcuni di questi file non sono stati controllati per malware (sono segnati qui sotto). Aprili solo se ti fidi del mittente.",
    unscanned_file: "non controllato",
    report: "Segnala questo link",
    report_ref: "Link segnalato:",
    locked: "Troppe password sbagliate da questa connessione. Riprova più tardi.",
    back: "Indietro",
};
const FR: T = T {
    title_pw: "Fichiers partagés avec vous",
    sub_pw: "Saisissez le mot de passe qui vous a été remis pour les ouvrir.",
    label: "Mot de passe",
    open: "Ouvrir",
    wrong: "Le lien ou le mot de passe n'est pas valide, ou le lien a expiré.",
    slow: "Trop de tentatives. Patientez un instant avant de réessayer.",
    busy: "Le service est occupé. Réessayez dans une minute.",
    fine: "Le mot de passe vous a été envoyé séparément du lien. Si vous ne l'avez pas, demandez-le à la personne qui vous a écrit.",
    files: "Fichiers",
    zip: "Tout télécharger en ZIP",
    download: "Télécharger",
    available: "Disponible jusqu'au",
    left: "restant",
    soon: "expire bientôt",
    legal: "Mentions légales et signalement",
    legal_title: "À propos de ce service",
    legal_body: "Cette page remet des fichiers qu'une personne a choisi de partager avec vous. Les fichiers ne sont pas publics : ils ne s'ouvrent qu'avec le lien et le mot de passe, et seulement jusqu'à la date indiquée. Rien ici n'est indexé par les moteurs de recherche.",
    abuse: "Pour signaler un abus ou demander le retrait d'un lien, écrivez à",
    home_sub: "Remise privée de fichiers. Si quelqu'un vous a envoyé un lien, ouvrez-le depuis votre message.",
    footer: "Envoyé avec ERI Share",
    unscanned: "Certains de ces fichiers n'ont pas pu être analysés contre les logiciels malveillants (ils sont signalés ci-dessous). Ne les ouvrez que si vous faites confiance à l'expéditeur.",
    unscanned_file: "non analysé",
    report: "Signaler ce lien",
    report_ref: "Lien signalé :",
    locked: "Trop de mots de passe erronés depuis cette connexion. Réessayez plus tard.",
    back: "Retour",
};

/// "<name> shared files with you", or the neutral title when there is no name. The name is plain text from the manifest (escaped by
/// the caller that puts it in a page).
fn heading(l: Lang, sharer: Option<&str>) -> String {
    match (sharer, l) {
        (Some(n), Lang::En) => format!("{n} shared files with you"),
        (Some(n), Lang::It) => format!("{n} ha condiviso dei file con te"),
        (Some(n), Lang::Fr) => format!("{n} a partagé des fichiers avec vous"),
        (None, _) => t(l).title_pw.to_owned(),
    }
}

fn t(l: Lang) -> &'static T {
    match l {
        Lang::En => &EN,
        Lang::It => &IT,
        Lang::Fr => &FR,
    }
}

pub fn esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '&' => o.push_str("&amp;"),
            '<' => o.push_str("&lt;"),
            '>' => o.push_str("&gt;"),
            '"' => o.push_str("&quot;"),
            '\'' => o.push_str("&#39;"),
            c => o.push(c),
        }
    }
    o
}

/// The report reference of a link page, `producer/id`, only when both are in their canonical spelling (it ends up in a link and a subject).
pub fn report_ref(producer: &str, id: &str) -> Option<String> {
    let ok = !producer.is_empty()
        && producer.len() <= 16
        && producer
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
    (ok && ids::valid_id(id)).then(|| format!("{producer}/{id}"))
}

fn shell(l: Lang, title: &str, body: &str) -> String {
    shell_ref(l, title, body, None)
}

fn shell_ref(l: Lang, title: &str, body: &str, report: Option<&str>) -> String {
    let x = t(l);
    let rep = report
        .map(|r| {
            format!(
                " &middot; <form class=\"inline\" method=\"post\" action=\"/legal\"><input type=\"hidden\" name=\"ref\" value=\"{}\"><button class=\"linkish\" type=\"submit\">{}</button></form>",
                esc(r),
                x.report
            )
        })
        .unwrap_or_default();
    format!(
        "<!doctype html><html lang=\"{}\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\
<meta name=\"robots\" content=\"noindex,nofollow\"><meta name=\"referrer\" content=\"no-referrer\"><meta name=\"color-scheme\" content=\"light dark\">\
<title>{}</title><link rel=\"stylesheet\" href=\"/assets/app.css\"><link rel=\"icon\" href=\"/assets/orb.svg\" type=\"image/svg+xml\"></head><body>\
<main><img class=\"orb\" src=\"/assets/orb.svg\" width=\"64\" height=\"64\" alt=\"\">{}</main>\
<footer>{} &middot; <a href=\"/legal\">{}</a>{}</footer></body></html>",
        l.code(),
        esc(title),
        body,
        x.footer,
        x.legal,
        rep
    )
}

/// The id is embedded only when it is a valid id (the caller passes a fixed dummy otherwise).
pub fn password(
    l: Lang,
    producer: &str,
    id: &str,
    msg: Option<&str>,
    sharer: Option<&str>,
) -> String {
    let x = t(l);
    let head = heading(l, sharer);
    let m = match msg {
        Some("wrong") => format!("<p class=\"msg bad\" role=\"alert\">{}</p>", x.wrong),
        Some("slow") => format!("<p class=\"msg bad\" role=\"alert\">{}</p>", x.slow),
        Some("busy") => format!("<p class=\"msg bad\" role=\"alert\">{}</p>", x.busy),
        Some("locked") => format!("<p class=\"msg bad\" role=\"alert\">{}</p>", x.locked),
        _ => String::new(),
    };
    shell_ref(
        l,
        &head,
        &format!(
            "<h1>{}</h1><p class=\"sub\">{}</p><form class=\"card\" method=\"post\" action=\"/{}/{}/unlock\" autocomplete=\"off\">{m}\
<label for=\"p\">{}</label><input id=\"p\" name=\"password\" type=\"password\" required autofocus maxlength=\"256\" autocomplete=\"off\" autocapitalize=\"off\" spellcheck=\"false\">\
<button type=\"submit\">{}</button></form><p class=\"fine\">{}</p>",
            esc(&head),
            x.sub_pw,
            esc(producer),
            esc(id),
            x.label,
            x.open,
            x.fine
        ),
        report_ref(producer, id).as_deref(),
    )
}

pub fn human_size(n: u64) -> String {
    const U: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut v = n as f64;
    let mut i = 0;
    while v >= 1000.0 && i < U.len() - 1 {
        v /= 1000.0;
        i += 1;
    }
    if i == 0 {
        format!("{n} B")
    } else {
        format!("{v:.1} {}", U[i])
    }
}

/// `YYYY-MM-DD HH:MM UTC` of a Unix time.
pub fn utc(ts: i64) -> String {
    let days = ts.div_euclid(86_400);
    let secs = ts.rem_euclid(86_400);
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!(
        "{y:04}-{m:02}-{d:02} {:02}:{:02} UTC",
        secs / 3600,
        (secs % 3600) / 60
    )
}

fn remaining(l: Lang, secs: i64) -> String {
    let x = t(l);
    let (n, u) = if secs >= 86_400 {
        (
            secs / 86_400,
            match l {
                Lang::En => "d",
                Lang::It => "g",
                Lang::Fr => "j",
            },
        )
    } else {
        (secs.max(0) / 3600, "h")
    };
    format!("{n}{u} {}", x.left)
}

pub fn listing(l: Lang, m: &Manifest, p: crate::policy::Policy, now: i64) -> String {
    let x = t(l);
    let left = m.expires - now;
    let soon = left < 86_400;
    let mut rows = String::new();
    for e in &m.entries {
        let (dir, leaf) = match e.path.rfind('/') {
            Some(i) => (&e.path[..=i], &e.path[i + 1..]),
            None => ("", e.path.as_str()),
        };
        // a preview is one more request for the file: with a download limit it would spend the allowance before the person chose
        let thumb = if e.inline && p.inline && e.size <= 5_000_000 && m.max_downloads.is_none() {
            format!(
                "<div class=\"thumb\"><img src=\"/{}/{}/f/{}?inline=1\" loading=\"lazy\" alt=\"{}\"></div>",
                m.producer,
                m.id,
                e.n,
                esc(leaf)
            )
        } else {
            String::new()
        };
        let flag = if e.unscanned {
            format!(" <span class=\"warn\">{}</span>", x.unscanned_file)
        } else {
            String::new()
        };
        rows += &format!(
            "<li><span class=\"nm\"><span class=\"dir\">{}</span>{}{flag}</span><span><a class=\"btn ghost\" href=\"/{}/{}/f/{}\" download>{}</a> <span class=\"sz\">{}</span></span>{thumb}</li>",
            esc(dir),
            esc(leaf),
            m.producer,
            m.id,
            e.n,
            x.download,
            human_size(e.size)
        );
    }
    let zip = if m.mode == "download" && p.zip && m.entries.len() > 1 {
        format!(
            "<a class=\"btn\" href=\"/{}/{}/zip\">{} ({})</a>",
            m.producer,
            m.id,
            x.zip,
            human_size(m.total_bytes())
        )
    } else {
        String::new()
    };
    let scan = if m.scan == "unscanned" {
        format!("<p class=\"msg\" role=\"status\">{}</p>", x.unscanned)
    } else {
        String::new()
    };
    let note = if m.note.is_empty() {
        String::new()
    } else {
        format!("<p class=\"note\" lang=\"\">{}</p>", esc(&m.note))
    };
    let who = m
        .sharer_label
        .as_deref()
        .map(|n| format!("<p class=\"sub\">{}</p>", esc(&heading(l, Some(n)))))
        .unwrap_or_default();
    shell_ref(
        l,
        &m.title,
        &format!(
            "<h1>{}</h1>{who}<p class=\"meta\"><span>{} <b>{}</b></span><span class=\"{}\">{}</span><span>{} {}</span></p>{scan}{note}\
<section class=\"card\"><div class=\"bar\"><span>{}</span>{zip}</div><ul class=\"files\">{rows}</ul></section>",
            esc(&m.title),
            x.available,
            utc(m.expires),
            if soon { "soon" } else { "" },
            if soon {
                x.soon.to_owned()
            } else {
                remaining(l, left)
            },
            m.entries.len(),
            x.files.to_lowercase(),
            x.files,
        ),
        report_ref(&m.producer, &m.id).as_deref(),
    )
}

/// An address a `mailto:` link can carry without surprises: one `@`, no spaces, quotes, angle brackets, `?`, `&` or `%`.
fn plain_address(c: &str) -> bool {
    let mut parts = c.split('@');
    let (Some(local), Some(host), None) = (parts.next(), parts.next(), parts.next()) else {
        return false;
    };
    let ok = |s: &str, extra: &str| {
        !s.is_empty()
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || extra.as_bytes().contains(&b))
    };
    ok(local, "._+-") && ok(host, ".-") && host.contains('.')
}

/// `report` is the `producer/id` of the link being reported (the posted form field `ref`), used only when it is in its canonical spelling.
pub fn legal(l: Lang, contact: &str, report: Option<&str>) -> String {
    let x = t(l);
    let reported = report
        .and_then(|r| r.split_once('/'))
        .and_then(|(p, i)| report_ref(p, i));
    let c = if contact.is_empty() {
        String::new()
    } else {
        let who = match (&reported, plain_address(contact)) {
            (Some(r), true) => format!(
                "<a href=\"mailto:{0}?subject={1}\">{0}</a>",
                esc(contact),
                esc(&format!("Report%20{r}"))
            ),
            (None, true) => format!("<a href=\"mailto:{0}\">{0}</a>", esc(contact)),
            _ => format!("<b>{}</b>", esc(contact)),
        };
        let r = reported
            .as_ref()
            .map(|r| format!("<p>{} <code>{}</code></p>", x.report_ref, esc(r)))
            .unwrap_or_default();
        format!("<p>{} {who}.</p>{r}", x.abuse)
    };
    // back to the link the person came from (the page that sent them here names it), or to the start page: a plain link, no script
    let back = reported
        .as_ref()
        .map_or_else(|| "/".to_owned(), |r| format!("/{r}"));
    shell(
        l,
        x.legal_title,
        &format!(
            "<h1>{}</h1><section class=\"card\"><p>{}</p>{c}</section><p><a class=\"btn ghost\" href=\"{}\">&larr; {}</a></p>",
            x.legal_title,
            x.legal_body,
            esc(&back),
            x.back
        ),
    )
}

pub fn home(l: Lang) -> String {
    shell(
        l,
        "ERI Share",
        &format!("<h1>ERI Share</h1><p class=\"sub\">{}</p>", t(l).home_sub),
    )
}

pub fn display_name(path: &str) -> &str {
    names::leaf(path)
}

/// Which notice: the link is on hold after a report, or a report was just taken. Neutral on purpose: no word on who reported or why.
pub enum Notice {
    Held,
    Reported,
    Busy,
}

pub fn notice(l: Lang, n: &Notice) -> String {
    let (title, body) = match (l, n) {
        (Lang::It, Notice::Held) => (
            "Link sospeso",
            "Questo link e' temporaneamente sospeso. Riprova piu' tardi o chiedi a chi te l'ha inviato.",
        ),
        (Lang::Fr, Notice::Held) => (
            "Lien suspendu",
            "Ce lien est temporairement suspendu. Reessayez plus tard ou demandez a la personne qui vous l'a envoye.",
        ),
        (_, Notice::Held) => (
            "Link on hold",
            "This link is on hold for now. Try again later, or ask whoever sent it to you.",
        ),
        (Lang::It, Notice::Reported) => (
            "Segnalazione ricevuta",
            "Grazie. Il link e' stato sospeso in attesa di una verifica da parte di chi lo ha creato.",
        ),
        (Lang::Fr, Notice::Reported) => (
            "Signalement recu",
            "Merci. Le lien est suspendu en attendant la verification de la personne qui l'a cree.",
        ),
        (_, Notice::Reported) => (
            "Report received",
            "Thank you. The link is on hold until the person who created it has looked at it.",
        ),
        (Lang::It, Notice::Busy) => (
            "Riprova",
            "Troppe segnalazioni da questa rete. Riprova piu' tardi.",
        ),
        (Lang::Fr, Notice::Busy) => (
            "Reessayez",
            "Trop de signalements depuis ce reseau. Reessayez plus tard.",
        ),
        (_, Notice::Busy) => (
            "Try again later",
            "Too many reports from this network. Try again later.",
        ),
    };
    shell(
        l,
        title,
        &format!("<h1>{title}</h1><section class=\"card\"><p>{body}</p></section>"),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escaping_and_dates() {
        assert_eq!(
            esc("<a href=\"x\">&'"),
            "&lt;a href=&quot;x&quot;&gt;&amp;&#39;"
        );
        assert_eq!(utc(0), "1970-01-01 00:00 UTC");
        assert_eq!(utc(1_790_000_000), "2026-09-21 14:13 UTC");
        assert_eq!(human_size(999), "999 B");
        assert_eq!(human_size(1_500_000), "1.5 MB");
    }

    #[test]
    fn language_choice() {
        assert_eq!(Lang::from_header(Some("it-IT,it;q=0.9,en;q=0.8")), Lang::It);
        assert_eq!(Lang::from_header(Some("de, fr;q=0.5")), Lang::Fr);
        assert_eq!(Lang::from_header(Some("de")), Lang::En);
        assert_eq!(Lang::from_header(None), Lang::En);
        // the q-values decide, not the order; q=0 excludes; other languages and `*` are English
        assert_eq!(Lang::from_header(Some("en;q=0.5, it;q=0.9")), Lang::It);
        assert_eq!(Lang::from_header(Some("fr-CA, en;q=0.8")), Lang::Fr);
        assert_eq!(Lang::from_header(Some("it;q=0, fr;q=0.1")), Lang::Fr);
        assert_eq!(Lang::from_header(Some("it;q=0")), Lang::En);
        assert_eq!(Lang::from_header(Some("de-DE,de;q=0.9,*;q=0.5")), Lang::En);
        assert_eq!(Lang::from_header(Some("es, pt;q=0.8, it;q=0.2")), Lang::It);
        assert_eq!(Lang::from_header(Some("IT-it")), Lang::It);
        assert_eq!(Lang::from_header(Some("it;q=bogus")), Lang::It);
        assert_eq!(Lang::from_header(Some("itx, fr")), Lang::Fr);
    }

    #[test]
    fn hostile_text_is_escaped_everywhere() {
        let mut m = crate::tests_support::sample();
        m.title = "<script>alert(1)</script>".into();
        m.note = "<img src=x onerror=alert(1)>".into();
        m.entries[0].path = "d\"><b>/e<script>.txt".into();
        let h = listing(Lang::En, &m, crate::policy::of("files").unwrap(), m.created);
        assert!(
            !h.contains("<script>") && !h.contains("<img src=x") && !h.contains("<b>/"),
            "{h}"
        );
    }
}
