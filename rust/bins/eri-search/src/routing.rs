// SPDX-License-Identifier: MPL-2.0
//! The query type, from the words of the query and the requested category. Deliberately crude: it only picks which provider order to
//! use, and a wrong guess costs a slightly worse first choice, never a wrong answer.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QType {
    News,
    Code,
    Local,
    General,
}

impl QType {
    pub fn as_str(self) -> &'static str {
        match self {
            QType::News => "news",
            QType::Code => "code",
            QType::Local => "local",
            QType::General => "general",
        }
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

pub fn classify(text: &str, categories: Option<&str>) -> QType {
    if categories.is_some_and(|c| c.split(',').any(|x| x.trim() == "news")) {
        return QType::News;
    }
    let lower = text.to_lowercase();
    let words: Vec<&str> = lower
        .split(|c: char| !(c.is_alphanumeric() || c == '\'' || c == '.'))
        .filter(|w| !w.is_empty())
        .collect();
    let has = |list: &[&str]| words.iter().any(|w| list.contains(w));
    if has(NEWS) {
        QType::News
    } else if has(LOCAL) {
        QType::Local
    } else if has(CODE) || lower.contains("::") || lower.contains("()") {
        QType::Code
    } else {
        QType::General
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn types() {
        assert_eq!(classify("ultime notizie sul Brasile", None), QType::News);
        assert_eq!(classify("anything", Some("general,news")), QType::News);
        assert_eq!(classify("meteo Parigi domani", None), QType::Local);
        assert_eq!(
            classify("rust tokio spawn_blocking error", None),
            QType::Code
        );
        assert_eq!(
            classify("storia della Repubblica di Venezia", None),
            QType::General
        );
    }
}
