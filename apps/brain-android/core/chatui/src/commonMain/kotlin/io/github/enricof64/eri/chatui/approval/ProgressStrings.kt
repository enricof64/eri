// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

/** The words of the progress list (SPEC §312.5b), en/it, mirroring the web's `tab.chat.progress.*`. */
data class ProgressStrings(
    val label: String,
    val tech: String,
    val more: (Int) -> String,
    val less: String,
    val footerRunning: (done: Int, total: Int) -> String,
    val footerDone: (done: Int, total: Int) -> String,
    val review: (Int) -> String,
    /** queued | searching | found | not_found | downloading | importing | done | failed | skipped | needs_action. */
    val status: (String) -> String,
    /** done | progress | queued | not_found | needs_action | failed | skipped, with the count. */
    val counter: (String, Int) -> String,
) {
    companion object {
        fun forLanguage(lang: String): ProgressStrings = if (lang.lowercase().startsWith("it")) italian() else english()

        fun english() = ProgressStrings(
            label = "Progress", tech = "Technical details", more = { "Show $it more" }, less = "Show less",
            footerRunning = { d, t -> "In progress: $d of $t done" }, footerDone = { d, t -> "Finished: $d of $t done" }, review = { "$it to review" },
            status = { when (it) {
                "searching" -> "Searching"; "found" -> "Found"; "not_found" -> "Not found"; "downloading" -> "Downloading"; "importing" -> "Importing"
                "done" -> "Done"; "failed" -> "Failed"; "skipped" -> "Skipped"; "needs_action" -> "Needs a choice"; else -> "Queued"
            } },
            counter = { k, n -> when (k) {
                "done" -> "$n done"; "progress" -> "$n in progress"; "queued" -> "$n queued"; "not_found" -> "$n not found"
                "needs_action" -> "$n to choose"; "failed" -> "$n failed"; else -> "$n skipped"
            } },
        )

        fun italian() = ProgressStrings(
            label = "Avanzamento", tech = "Dettagli tecnici", more = { "Mostra altre $it" }, less = "Mostra meno",
            footerRunning = { d, t -> "In corso: $d di $t fatti" }, footerDone = { d, t -> "Finito: $d di $t fatti" }, review = { "$it da rivedere" },
            status = { when (it) {
                "searching" -> "In ricerca"; "found" -> "Trovato"; "not_found" -> "Non trovato"; "downloading" -> "In download"; "importing" -> "In importazione"
                "done" -> "Fatto"; "failed" -> "Fallito"; "skipped" -> "Saltato"; "needs_action" -> "Serve una scelta"; else -> "In coda"
            } },
            counter = { k, n -> val one = n == 1; when (k) {
                "done" -> if (one) "$n fatto" else "$n fatti"; "progress" -> "$n in corso"; "queued" -> "$n in coda"
                "not_found" -> if (one) "$n non trovato" else "$n non trovati"; "needs_action" -> "$n da scegliere"
                "failed" -> if (one) "$n fallito" else "$n falliti"; else -> if (one) "$n saltato" else "$n saltati"
            } },
        )
    }
}
