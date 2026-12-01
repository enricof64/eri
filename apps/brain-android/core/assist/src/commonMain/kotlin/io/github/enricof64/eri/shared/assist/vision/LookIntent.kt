// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.vision

/**
 * «Guarda lo schermo» detto o scritto (P3 «Occhi», SPEC §1.3).
 *
 * Funzione pura: decide se una frase chiede a ERI di GUARDARE ciò che c'è sul
 * telefono (schermo o pagina). Solo allora l'app allega lo screenshot: il testo
 * dello schermo va già nel `context` di ogni turno, l'immagine no.
 *
 * Italiano, francese e inglese. Volutamente stretta: un falso positivo manda
 * un'immagine dello schermo che l'utente non voleva mandare, un falso negativo
 * costa solo un tocco su «Guarda».
 */
object LookIntent {

    private val patterns: List<Regex> = listOf(
        // ── italiano ────────────────────────────────────────────────────────
        // «guarda lo schermo», «guarda qui», «dai un'occhiata (allo schermo)»
        """\bguarda(?:mi)?\s+(?:lo\s+schermo|sullo\s+schermo|qui|qua|questa?\s+(?:pagina|schermata|foto|immagine|cosa)|cosa\s+c'?e)\b""",
        """\b(?:dai|dare|da)\s+un'?\s*occhiata\b""",
        // «cosa vedi (sullo schermo)?», «cosa c'è sullo schermo/qui»
        """\bcosa\s+vedi\b""",
        """\b(?:che\s+)?cosa\s+c'?e\s+(?:sullo\s+schermo|qui|qua|in\s+questa\s+(?:pagina|schermata|foto|immagine))\b""",
        // «di cosa parla questa pagina/questo articolo», «cos'è questa pagina»
        """\bdi\s+(?:che\s+)?cosa\s+parla\s+(?:questa?|questo)\b""",
        """\bcos'?e\s+(?:questa?|questo)\s+(?:pagina|schermata|sito|articolo|app|foto|immagine|cosa)\b""",
        // «leggi qui», «leggimi lo schermo», «leggi questa pagina»
        """\blegg(?:i|imi)\s+(?:qui|qua|lo\s+schermo|quello\s+che\s+c'?e|questa?\s+(?:pagina|schermata|messaggio|mail))\b""",
        // «riassumi (questa pagina|lo schermo|qui)»
        """\briassum(?:i|imi)\s+(?:qui|lo\s+schermo|questa?\s+(?:pagina|schermata|articolo)|questo\s+articolo)\b""",
        // «cosa c'è scritto sullo schermo»; NON «lo schermo» da solo («spegni lo schermo»)
        """\bsullo\s+schermo\b""",
        // ── français ────────────────────────────────────────────────────────
        """\bregarde(?:z)?\s+(?:l'?\s*ecran|ici|cette\s+(?:page|image|photo))\b""",
        """\bqu'?est-ce\s+que\s+tu\s+vois\b""",
        """\bqu'?est-ce\s+qu'?il\s+y\s+a\s+(?:a\s+l'?\s*ecran|sur\s+l'?\s*ecran|ici)\b""",
        """\bde\s+quoi\s+parle\s+(?:cette|cet|ce)\b""",
        """\blis(?:-moi)?\s+(?:ici|ca|l'?\s*ecran|cette\s+page|ce\s+(?:message|texte))\b""",
        """\b(?:sur|a)\s+l'?\s*ecran\b""",
        // ── English ─────────────────────────────────────────────────────────
        """\blook\s+at\s+(?:the\s+|my\s+|this\s+)?(?:screen|page|this|it)\b""",
        """\bwhat(?:'s|\s+is)\s+on\s+(?:the\s+|my\s+)?screen\b""",
        """\bwhat\s+do\s+you\s+see\b""",
        """\bwhat(?:'s|\s+is)\s+this\s+(?:page|article|site|screen)\b""",
        """\bwhat\s+is\s+this\s+(?:page|article)\s+about\b""",
        """\bwhat(?:'s|\s+is)\s+this\s+about\b""",
        """\bread\s+(?:this|it|the\s+screen|this\s+page)\b""",
        """\bsummari[sz]e\s+(?:this|the\s+screen|this\s+page)\b""",
    ).map { Regex(it) }

    /** `true` se [text] chiede di guardare lo schermo/la pagina/la foto. */
    fun matches(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        val n = normalize(text)
        return patterns.any { it.containsMatchIn(n) }
    }

    /**
     * Minuscole, accenti tolti (à→a, è→e, ç→c…), apostrofi tipografici
     * unificati, spazi compressi: le regole sopra si scrivono una volta sola.
     */
    internal fun normalize(text: String): String {
        val sb = StringBuilder(text.length)
        for (c in text.lowercase()) {
            sb.append(
                when (c) {
                    'à', 'á', 'â', 'ä', 'ã' -> 'a'
                    'è', 'é', 'ê', 'ë' -> 'e'
                    'ì', 'í', 'î', 'ï' -> 'i'
                    'ò', 'ó', 'ô', 'ö', 'õ' -> 'o'
                    'ù', 'ú', 'û', 'ü' -> 'u'
                    'ç' -> 'c'
                    '’', '‘', '`', '´' -> '\''
                    '\n', '\t', ' ' -> ' '
                    else -> c
                },
            )
        }
        return sb.toString().replace(Regex("\\s+"), " ").trim()
    }
}
