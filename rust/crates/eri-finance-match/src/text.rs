// SPDX-License-Identifier: MPL-2.0
//! Text normalisation and merchant keys. A faithful port of `cashflow.fold`, `cashflow.merchant`,
//! `cashflow.mkey` and `plan.merchants.normalise`: stored rules and aliases carry these keys, so a
//! different key would silently break them (held by `shared/finance-match-golden`).

use regex::Regex;
use std::sync::OnceLock;
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::canonical_combining_class;

pub const NO_DESCRIPTION: &str = "(senza descrizione)";

/// NFKD, combining marks dropped, upper case, white space collapsed.
pub fn fold(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut first = true;
    let stripped: String = s
        .nfkd()
        .filter(|c| canonical_combining_class(*c) == 0)
        .collect::<String>()
        .to_uppercase();
    for w in stripped.split_whitespace() {
        if !first {
            out.push(' ');
        }
        out.push_str(w);
        first = false;
    }
    out
}

fn rx(cell: &'static OnceLock<Regex>, p: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(p).expect("static pattern"))
}

fn merchant_rxs() -> &'static [Regex] {
    static C: OnceLock<Vec<Regex>> = OnceLock::new();
    C.get_or_init(|| {
        [
            r"^FACTURE CARTE DU \d{6} (.+?)(?: CARTE \d{4}X*.*)?$",
            r"^PRLV SEPA (.+?)(?: (?:MDT|ECH|ID EMETTEUR)/.*)?$",
            r"^VIR SEPA (?:INST )?RECU /DE (.+?)(?: /.*)?$",
            r"^VIR SEPA (?:INST )?EMIS .*?/BEN (.+?)(?: /.*)?$",
            r"^VIR (?:SEPA )?(?:INST )?EMIS /MOTIF (.+?)(?: /.*)?$",
            r"^VIR CPTE A CPTE (?:RECU|EMIS) /DE (.+?)(?: /.*)?$",
            r"^(?:PAGAMENTO POS|PAGAMENTO|ADDEBITO SDD|ADDEBITO DIRETTO|BONIFICO (?:A|DA)?) ?(.+)$",
        ]
        .iter()
        .map(|p| Regex::new(p).expect("static pattern"))
        .collect()
    })
}

/// `FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX` -> `EXAMPLEMART`.
pub fn merchant(desc: &str) -> String {
    static NOISE: OnceLock<Regex> = OnceLock::new();
    static DIG: OnceLock<Regex> = OnceLock::new();
    static CHARS: OnceLock<Regex> = OnceLock::new();
    let mut d = fold(desc);
    if d.is_empty() {
        return NO_DESCRIPTION.to_string();
    }
    for r in merchant_rxs() {
        if let Some(g) = r.captures(&d).and_then(|c| c.get(1))
            && !g.as_str().trim().is_empty()
        {
            d = g.as_str().to_string();
            break;
        }
    }
    if let Some(i) = d.find(" | ") {
        d.truncate(i);
    }
    let d = rx(&DIG, r"\d+").replace_all(&d, " ").into_owned();
    let d = rx(
        &NOISE,
        r"\b(?:PENDING|PAYLI\w*|PARIS|CARTE|FRA|FR|IT|SA|SAS|SARL|SPA|SRL|S\.A\.)\b|[*#]|\d+",
    )
    .replace_all(&d, " ")
    .into_owned();
    let d = rx(&CHARS, r"[^A-Z&.' -]").replace_all(&d, " ").into_owned();
    let mut toks: Vec<&str> = Vec::new();
    for t in d.split_whitespace() {
        if (t.chars().count() > 1 || t == "&") && toks.last() != Some(&t) {
            toks.push(t);
        }
    }
    toks.truncate(3);
    if toks.is_empty() {
        NO_DESCRIPTION.to_string()
    } else {
        toks.join(" ")
    }
}

/// Grouping key of a merchant: the first two words, 8 characters each.
pub fn mkey(m: &str) -> String {
    m.split_whitespace()
        .take(2)
        .map(|t| t.chars().take(8).collect::<String>())
        .collect::<Vec<_>>()
        .join(" ")
}

#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct Merchant {
    pub key: String,
    pub display: String,
    /// A payment to a named individual: no merchant, never a subscription.
    pub person_like: bool,
}

/// The processor-prefix shapes (generic, installer-extendable) and the person-transfer words.
pub struct Normaliser {
    shapes: Vec<(Regex, bool)>,
}

impl Default for Normaliser {
    fn default() -> Self {
        Normaliser::new(&[]).expect("default shapes")
    }
}

fn person_words() -> &'static [Regex] {
    static C: OnceLock<Vec<Regex>> = OnceLock::new();
    C.get_or_init(|| {
        [
            r"\b(?:VIR(?:EMENT)?|BONIFICO|TRANSFER|GIROCONTO|PAYMENT\s+TO|SEPA\s+CREDIT\s+TRANSFER)\b.*\b(?:INST(?:ANT)?|EMIS|EMESSO|ORDINARIO|TO)\b",
            r"^(?:VIR|VIREMENT|BONIFICO|TRANSFER)\s+(?:SEPA\s+)?(?:INST(?:ANT)?\s+)?(?:EMIS|A|TO)\b",
            r"\bINSTANT\s+PAYMENT\s+TO\b",
        ]
        .iter()
        .map(|p| Regex::new(p).expect("static pattern"))
        .collect()
    })
}

/// True when the description reads as a transfer to a named person.
pub fn is_person_transfer(desc: &str) -> bool {
    static CARD: OnceLock<Regex> = OnceLock::new();
    let d = fold(desc);
    if rx(
        &CARD,
        r"\b(?:PRLV|SDD|ADDEBITO|DIRECT\s*DEBIT|FACTURE\s+CARTE|CARTE|CARD|POS)\b",
    )
    .is_match(&d)
    {
        return false;
    }
    person_words().iter().any(|r| r.is_match(&d))
}

fn country() -> &'static Regex {
    static C: OnceLock<Regex> = OnceLock::new();
    rx(&C, r"\s+(?:[A-Z]{2}|FRA|ITA|DEU|GBR|USA|IRL|LUX|NLD|ESP)$")
}

fn card_prefix() -> &'static Regex {
    static C: OnceLock<Regex> = OnceLock::new();
    rx(
        &C,
        r"^(FACTURE CARTE DU \d{6} |PAGAMENTO POS |PAGAMENTO )(.+)$",
    )
}

impl Normaliser {
    /// `extra`: more processor-prefix shapes, regexes anchored with `^`.
    pub fn new(extra: &[String]) -> Result<Normaliser, String> {
        let mut shapes: Vec<(Regex, bool)> = Vec::new();
        for p in [
            r"^PAYPAL\s*\*\s*",
            r"^SQ\s*\*\s*",
            r"^STRIPE\s*\*?\s*",
            r"^SUMUP\s*\*\s*",
            r"^PP\s*\*\s*",
            r"^CKO\s*\*\s*",
        ] {
            shapes.push((Regex::new(p).map_err(|e| e.to_string())?, false));
        }
        // `GOOGLE *` is a prefix only when something follows it.
        shapes.push((
            Regex::new(r"^GOOGLE\s*\*\s*(\S)").map_err(|e| e.to_string())?,
            true,
        ));
        for p in extra {
            if p.len() > 120 || !p.starts_with('^') {
                return Err(
                    "a processor shape is a regex anchored with ^, up to 120 characters".into(),
                );
            }
            shapes.push((
                Regex::new(p).map_err(|_| "a processor shape is not a valid regex".to_string())?,
                false,
            ));
        }
        Ok(Normaliser { shapes })
    }

    fn strip(&self, s: &str) -> Option<String> {
        for (r, keep) in &self.shapes {
            if r.is_match(s) {
                let out = r.replace(s, if *keep { "$1" } else { "" }).into_owned();
                if out != s {
                    return Some(out);
                }
            }
        }
        None
    }

    pub fn normalise(&self, desc: &str) -> Merchant {
        let mut d = fold(desc);
        if d.is_empty() {
            return Merchant::default();
        }
        if is_person_transfer(desc) {
            return Merchant {
                person_like: true,
                ..Merchant::default()
            };
        }
        for _ in 0..2 {
            if let Some(d2) = self.strip(&d) {
                d = d2;
            }
            if let Some(c) = card_prefix().captures(&d) {
                let (pre, inner) = (c[1].to_string(), c[2].to_string());
                if let Some(inner2) = self.strip(&inner) {
                    d = format!("{pre}{inner2}");
                }
            }
        }
        let disp = merchant(&d);
        if disp == NO_DESCRIPTION {
            return Merchant::default();
        }
        let disp = if disp.split_whitespace().count() > 1 {
            country().replace(&disp, "").into_owned()
        } else {
            disp
        };
        Merchant {
            key: mkey(&disp),
            display: disp,
            person_like: false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fold_strips_accents_and_collapses() {
        assert_eq!(fold("  Caf\u{e9}   d\u{e9}j\u{e0} vu "), "CAFE DEJA VU");
    }

    #[test]
    fn card_noise() {
        assert_eq!(
            merchant("FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX"),
            "EXAMPLEMART"
        );
        assert_eq!(mkey("AMAZON PAYMENTS PARIS"), "AMAZON PAYMENTS");
        assert_eq!(merchant("1234"), NO_DESCRIPTION);
    }

    #[test]
    fn processor_wrapper_and_person_transfer() {
        let n = Normaliser::default();
        let m = n.normalise("PAYPAL *EXAMPLEMART 35314369001");
        assert_eq!(m.display, "EXAMPLEMART");
        assert!(n.normalise("VIR SEPA INST EMIS /MOTIF loyer").person_like);
        assert!(!n.normalise("PRLV SEPA STREAMCO").person_like);
        assert_eq!(n.normalise("GOOGLE *").key, "GOOGLE");
        assert_eq!(n.normalise("GOOGLE *DEMOAPP").display, "DEMOAPP");
    }
}
