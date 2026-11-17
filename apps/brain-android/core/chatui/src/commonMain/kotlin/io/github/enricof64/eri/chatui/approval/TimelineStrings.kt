package io.github.enricof64.eri.chatui.approval

/** The words of the turn timeline (SPEC §312.5), en/it, mirroring the web's `tab.chat.now.*`, `tab.chat.think.*`, `tab.chat.steps.*`. */
data class TimelineStrings(
    val steps: (Int) -> String,
    val stepsSoFar: (Int) -> String,
    val thinkRunning: String,
    val thinkDone: (Int) -> String,
    val used: (String) -> String,
    val usedN: (String, Int) -> String,
    val consulting: (String) -> String,
    val consulted: (String) -> String,
    val loop: (String, Int) -> String,
    val failed: String,
    val expand: String,
    val collapse: String,
    val label: String,
    val progressSummary: String = "",
) {
    companion object {
        fun forLanguage(lang: String): TimelineStrings = if (lang.lowercase().startsWith("it")) italian() else english()

        fun english() = TimelineStrings(
            steps = { if (it == 1) "$it step" else "$it steps" }, stepsSoFar = { if (it == 1) "$it step so far" else "$it steps so far" },
            thinkRunning = "Reasoning…", thinkDone = { "Reasoned for $it s" },
            used = { "Used $it" }, usedN = { t, n -> "Used $t ($n)" }, consulting = { "Asking $it…" }, consulted = { "Asked $it" },
            loop = { t, n -> "Repeated $t $n times: stopped" }, failed = "failed",
            expand = "Show", collapse = "Hide", label = "Answer steps",
        )

        fun italian() = TimelineStrings(
            steps = { if (it == 1) "$it passaggio" else "$it passaggi" }, stepsSoFar = { if (it == 1) "$it passaggio finora" else "$it passaggi finora" },
            thinkRunning = "Sta ragionando…", thinkDone = { "Ha ragionato per $it s" },
            used = { "Ha usato $it" }, usedN = { t, n -> "Ha usato $t ($n)" }, consulting = { "Chiedo a $it…" }, consulted = { "Ha chiesto a $it" },
            loop = { t, n -> "Ripetuto $t $n volte: fermato" }, failed = "non riuscito",
            expand = "Mostra", collapse = "Nascondi", label = "Passaggi della risposta",
        )
    }
}
