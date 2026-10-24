package io.github.enricof64.eri.car

/**
 * La conversazione «ERI» mostrata come chat nelle notifiche di Android Auto
 * ([CarChat]): gli ultimi messaggi, in ordine. Pura, senza Android: si prova
 * coi test.
 *
 * Android Auto legge ad alta voce solo i messaggi NON letti dell'ultima
 * notifica e annuncia la notifica solo se l'ultimo messaggio NON è di chi usa
 * il telefono: per questo dopo ogni risposta dell'utente ERI aggiunge sempre la
 * sua (anche un errore), e la cronologia resta corta.
 */
class CarChatLog(private val max: Int = MAX_MESSAGES) {
    data class Message(val fromEri: Boolean, val text: String, val atMillis: Long)

    private val items = ArrayDeque<Message>()

    val messages: List<Message> get() = items.toList()

    /** L'ultimo messaggio è di ERI: Android Auto può annunciarlo e proporre «Rispondi». */
    val endsWithEri: Boolean get() = items.lastOrNull()?.fromEri == true

    fun user(text: String, at: Long) = add(Message(fromEri = false, text = clean(text), atMillis = at))

    fun eri(text: String, at: Long) = add(Message(fromEri = true, text = clean(text), atMillis = at))

    fun clear() = items.clear()

    private fun add(m: Message) {
        if (m.text.isEmpty()) return
        items.addLast(m)
        while (items.size > max) items.removeFirst()
    }

    companion object {
        const val MAX_MESSAGES = 6

        /** Il saluto con cui la conversazione si apre quando l'auto si collega. */
        const val GREETING = "Sono qui. Rispondi a questo messaggio per chiedermi qualcosa."

        /**
         * Testo adatto a essere LETTO dall'auto: niente markdown, spazi
         * compattati, al massimo [MAX_CHARS] caratteri (la voce dell'auto legge
         * tutto: una risposta lunga alla guida è troppo).
         */
        fun clean(text: String): String {
            val plain = text
                .replace(Regex("```[\\s\\S]*?```"), " ")
                .replace(Regex("[*_`#>]+"), "")
                .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
                .replace(Regex("\\s+"), " ")
                .trim()
            return if (plain.length <= MAX_CHARS) plain else plain.take(MAX_CHARS - 1).trimEnd() + "…"
        }

        const val MAX_CHARS = 600
    }
}
