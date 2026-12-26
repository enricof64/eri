// SPDX-License-Identifier: MPL-2.0
//! The query type, from rules anyone can read. It only picks which provider order to use, and a wrong guess costs a slightly worse
//! first choice, never a wrong answer. The first rule that matches wins, in this order:
//!
//! 1. `news_category`: the caller asked for the `news` category;
//! 2. `freshness`: the caller gave a time range (day, week, month, year): the question is about something recent;
//! 3. `news_word`: a news word (news, today, latest, breaking...);
//! 4. `local_word`: weather, opening hours, nearby...;
//! 5. `code_word`: a programming word or a code-looking token;
//! 6. `lookup_phrase`: starts like a definition or a biography question (what is, who was, definition of, storia di...);
//! 7. `short_name`: one to `short_words` plain words with no digit: the name of a thing (Napoleon, Treaty of Versailles);
//! 8. `default`: general.
//!
//! The word lists are the defaults below plus the operator's `[routing.classifier]` additions.

use crate::providers::Freshness;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QType {
    News,
    Code,
    Local,
    /// lookup of a thing, a definition, a person: the offline encyclopedia first
    Encyclopedic,
    General,
}

impl QType {
    pub fn as_str(self) -> &'static str {
        match self {
            QType::News => "news",
            QType::Code => "code",
            QType::Local => "local",
            QType::Encyclopedic => "encyclopedic",
            QType::General => "general",
        }
    }
    pub fn parse(s: &str) -> Option<QType> {
        [
            QType::News,
            QType::Code,
            QType::Local,
            QType::Encyclopedic,
            QType::General,
        ]
        .into_iter()
        .find(|t| t.as_str() == s)
    }
}

const NEWS: &[&str] = &[
    "news",
    "notizie",
    "notizia",
    "ultime",
    "oggi",
    "ieri",
    "latest",
    "breaking",
    "today",
    "yesterday",
    "actualités",
    "actualites",
    "aujourd'hui",
    "hier",
    "headlines",
    "sciopero",
    "election",
    "elezioni",
    "recent",
    "recenti",
];
const CODE: &[&str] = &[
    "github",
    "stackoverflow",
    "traceback",
    "exception",
    "segfault",
    "compile",
    "compiler",
    "npm",
    "cargo",
    "pip",
    "docker",
    "kubernetes",
    "rust",
    "python",
    "javascript",
    "typescript",
    "golang",
    "kotlin",
    "swift",
    "sql",
    "regex",
    "api",
    "sdk",
    "cli",
    "git",
    "bug",
    "error",
    "errore",
    "crate",
    "library",
    "framework",
];
const LOCAL: &[&str] = &[
    "weather",
    "meteo",
    "météo",
    "forecast",
    "previsioni",
    "near",
    "nearby",
    "vicino",
    "dintorni",
    "orari",
    "opening",
    "restaurant",
    "ristorante",
    "pharmacy",
    "farmacia",
    "pharmacie",
    "map",
    "mappa",
    "traffic",
    "traffico",
];
const LOOKUP: &[&str] = &[
    "what is",
    "what are",
    "what was",
    "who was",
    "who is",
    "who were",
    "define ",
    "definition of",
    "meaning of",
    "history of",
    "biography of",
    "chi era",
    "chi è",
    "chi e'",
    "che cos'è",
    "cos'è",
    "cosa è",
    "definizione di",
    "significato di",
    "storia di",
    "qu'est-ce que",
    "qui était",
    "qui est",
    "définition de",
    "histoire de",
];

#[derive(Clone, Debug)]
pub struct Classifier {
    news: Vec<String>,
    code: Vec<String>,
    local: Vec<String>,
    lookup: Vec<String>,
    short_words: usize,
}

/// The operator's additions to the word lists.
#[derive(Clone, Debug, Default)]
pub struct Extra {
    pub news: Vec<String>,
    pub code: Vec<String>,
    pub local: Vec<String>,
    pub lookup: Vec<String>,
    pub short_words: usize,
}

fn merge(base: &[&str], extra: &[String]) -> Vec<String> {
    base.iter()
        .map(|s| s.to_string())
        .chain(
            extra
                .iter()
                .map(|s| s.trim().to_lowercase())
                .filter(|s| !s.is_empty()),
        )
        .collect()
}

impl Default for Classifier {
    fn default() -> Self {
        Self::new(&Extra {
            short_words: 3,
            ..Default::default()
        })
    }
}

impl Classifier {
    pub fn new(e: &Extra) -> Classifier {
        Classifier {
            news: merge(NEWS, &e.news),
            code: merge(CODE, &e.code),
            local: merge(LOCAL, &e.local),
            lookup: merge(LOOKUP, &e.lookup),
            short_words: e.short_words,
        }
    }

    /// The type and the name of the rule that decided (a short fixed label, safe as a metric label).
    pub fn classify(
        &self,
        text: &str,
        categories: Option<&str>,
        freshness: Option<Freshness>,
    ) -> (QType, &'static str) {
        if categories.is_some_and(|c| c.split(',').any(|x| x.trim() == "news")) {
            return (QType::News, "news_category");
        }
        if freshness.is_some() {
            return (QType::News, "freshness");
        }
        let lower = text.trim().to_lowercase();
        let words: Vec<&str> = lower
            .split(|c: char| !(c.is_alphanumeric() || c == '\'' || c == '.'))
            .filter(|w| !w.is_empty())
            .collect();
        let has = |list: &[String]| words.iter().any(|w| list.iter().any(|x| x == w));
        if has(&self.news) {
            return (QType::News, "news_word");
        }
        if has(&self.local) {
            return (QType::Local, "local_word");
        }
        if has(&self.code) || lower.contains("::") || lower.contains("()") {
            return (QType::Code, "code_word");
        }
        let padded = format!("{lower} ");
        if self.lookup.iter().any(|p| padded.starts_with(p.as_str())) {
            return (QType::Encyclopedic, "lookup_phrase");
        }
        if !words.is_empty()
            && words.len() <= self.short_words
            && !lower.chars().any(|c| c.is_ascii_digit())
        {
            return (QType::Encyclopedic, "short_name");
        }
        (QType::General, "default")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules() {
        let c = Classifier::default();
        let t = |q: &str| c.classify(q, None, None);
        assert_eq!(t("ultime notizie sul Brasile"), (QType::News, "news_word"));
        assert_eq!(
            c.classify("anything", Some("general,news"), None).0,
            QType::News
        );
        assert_eq!(
            c.classify(
                "anything at all in this long query",
                None,
                Some(Freshness::Week)
            ),
            (QType::News, "freshness")
        );
        assert_eq!(t("meteo Parigi domani").0, QType::Local);
        assert_eq!(t("rust tokio spawn_blocking error").0, QType::Code);
        assert_eq!(
            t("what is a mutex in rust").0,
            QType::Code,
            "a code word wins over a lookup phrase"
        );
        assert_eq!(
            t("Who was Napoleon III?"),
            (QType::Encyclopedic, "lookup_phrase")
        );
        assert_eq!(t("Napoleon"), (QType::Encyclopedic, "short_name"));
        assert_eq!(
            t("history of the roman empire after Constantine and the later emperors").0,
            QType::Encyclopedic
        );
        assert_eq!(
            t("migliori idee per un weekend lungo sul lago di Como"),
            (QType::General, "default")
        );
    }
}
