// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

/** The words of the compact outcome rows (SPEC §312.4), en/it, mirroring the web's `tab.chat.approval.outcome.*`. */
data class OutcomeStrings(
    /** done | requested | failed | partial | denied | expired | cancelled. */
    val status: (String) -> String,
    val details: String,
    val tech: String,
    val expand: String,
    val collapse: String,
    val groupTitle: (Int) -> String,
) {
    /** «12 done, 2 failed, 1 expired». */
    fun counts(counts: List<Pair<String, Int>>): String = counts.joinToString(", ") { (s, n) -> "$n ${status(s).lowercase()}" }

    companion object {
        fun forLanguage(lang: String): OutcomeStrings = if (lang.lowercase().startsWith("it")) italian() else english()

        fun english() = OutcomeStrings(
            status = { when (it) {
                "requested" -> "Requested"; "failed" -> "Failed"; "partial" -> "Partial"; "denied" -> "Denied"
                "expired" -> "Expired"; "cancelled" -> "Cancelled"; else -> "Done"
            } },
            details = "Details", tech = "Technical details", expand = "Show details", collapse = "Hide details",
            groupTitle = { "$it confirmations" },
        )

        fun italian() = OutcomeStrings(
            status = { when (it) {
                "requested" -> "Richiesto"; "failed" -> "Non riuscito"; "partial" -> "Parziale"; "denied" -> "Negato"
                "expired" -> "Scaduto"; "cancelled" -> "Annullato"; else -> "Fatto"
            } },
            details = "Dettagli", tech = "Dettagli tecnici", expand = "Mostra i dettagli", collapse = "Nascondi i dettagli",
            groupTitle = { "$it conferme" },
        )
    }
}
