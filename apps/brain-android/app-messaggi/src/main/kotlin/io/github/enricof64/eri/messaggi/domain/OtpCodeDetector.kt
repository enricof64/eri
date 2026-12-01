// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/**
 * Finds a one-time verification code (2FA / OTP) in the text of a message — pure Kotlin, no Android types, so it runs
 * as a plain JVM test and nothing about a message ever has to leave the phone to be classified.
 *
 * The rule is deliberately conservative: a wrong «Copy code» button on a normal message is noise, but a missing one
 * only costs the person a manual copy, so when in doubt it says `null`.
 *
 *  1. No keyword, no code. A keyword is `code`/`codice`/`OTP`/`PIN`/`passcode`/`password`/`mot de passe`/`one-time`/
 *     `monouso` (strong) or `verification`/`vérification`/`verifica`/`authentification`/`authentication`/
 *     `autenticazione`/`sécurité`/`sicurezza`/`conferma`/`confirm`/`confirmation`/`validation`… (weak: the code must
 *     follow it directly, only `:`, `è`, `is`, `est` in between). `è:` / `is:` / `est :` are connectors, not keywords.
 *  2. A candidate is 4-8 digits, optionally written `123-456` / `123 456` / `1234-5678`, or — only right after a strong
 *     keyword — 5-8 upper-case letters and digits (`A7K9Q2`).
 *  3. A candidate is thrown away when it looks like something else: part of a longer or grouped number (a phone number,
 *     `12/05/2026`, `14:30`, `1.234,50`), an amount (`€`, `$`, `EUR`…), a quantity (`min`, `km`, `%`…), a year not
 *     placed right after the keyword, part of a URL, or introduced by an order / tracking / invoice / phone / postal
 *     word (`ordine`, `order #`, `commande`, `tracking`, `tel`, `CAP`…).
 *  4. Of the survivors the one nearest a keyword wins (keyword before it, up to [MAX_GAP_BEFORE] characters, or after
 *     it, up to [MAX_GAP_AFTER]); a keyword used as a qualifier (`codice fiscale`, `promo code`, `code postal`,
 *     `tracking code`…) never counts.
 *  5. Texts longer than [MAX_TEXT_LENGTH] characters are never a verification code message.
 *
 * Italian, English and French. The result is the code without separators (`123-456` → `123456`).
 */
object OtpCodeDetector {
    const val MAX_TEXT_LENGTH = 600
    private const val MAX_GAP_BEFORE = 50
    private const val MAX_GAP_AFTER = 36

    /** The code in [text], or `null` when there is none. */
    fun detect(text: String?): String? {
        if (text.isNullOrBlank() || text.length > MAX_TEXT_LENGTH) return null
        val keywords = findKeywords(text)
        if (keywords.isEmpty()) return null

        var best: Pair<Int, Candidate>? = null
        for (candidate in findCandidates(text)) {
            if (isRejected(text, candidate)) continue
            val distance = bestDistance(text, candidate, keywords) ?: continue
            if (best == null || distance < best.first) best = distance to candidate
        }
        return best?.second?.code
    }

    /** Is [code] shaped like something [detect] can return? Used to refuse a foreign extra on the copy action. */
    fun isPlausibleCode(code: String?): Boolean = code != null && SHAPE.matches(code)

    // ───────────────────────────── keywords ─────────────────────────────

    private class Keyword(val start: Int, val end: Int, val strong: Boolean)

    private val STRONG = Regex(
        """(?<![\p{L}\p{N}])(codes?|codic[ei]|otp|pin|passcode|passcodes|passwords?|mot\s+de\s+passe|mots\s+de\s+passe|""" +
            """one[-\s]?time|monouso|usa\s+e\s+getta)(?![\p{L}\p{N}])""",
        RegexOption.IGNORE_CASE,
    )
    private val WEAK = Regex(
        """(?<![\p{L}\p{N}])(verification|v[ée]rification|verifica|verify|authentification|authentication|autenticazione|""" +
            """s[ée]curit[ée]|sicurezza|security|conferma|confirm|confirmation|confirmer|convalida|validation|valider)(?![\p{L}\p{N}])""",
        RegexOption.IGNORE_CASE,
    )

    /** A strong keyword used as a qualifier of something else is not a verification-code keyword. */
    private val QUALIFIER_BEFORE = setOf(
        "promo", "promotional", "promozionale", "discount", "sconto", "coupon", "zip", "postal", "postale", "tracking", "country",
        "area", "dial", "source", "qr", "bar", "barcode", "referral", "invite", "gift", "voucher", "buono", "cadeau", "parrainage",
        "colour", "color", "couleur", "dress", "morse", "html", "css", "order", "ordine", "commande", "invoice", "fattura", "facture",
    )
    private val QUALIFIER_AFTER = setOf(
        "postal", "postale", "fiscale", "cliente", "client", "customer", "promo", "promozionale", "promotionnel", "sconto",
        "réduction", "reduction", "discount", "coupon", "ordine", "commande", "order", "tracking", "suivi", "colis", "spedizione",
        "ateco", "iban", "bic", "swift", "pays", "paese", "country", "area", "source", "sorgente", "barre", "barcode", "invito",
        "invitation", "parrain", "article", "prodotto", "product", "produit", "fattura", "invoice", "facture", "pratica", "ticket",
    )
    private val LINK_WORDS = setOf("de", "di", "du", "d", "of", "del", "della", "delle", "dei", "la", "le", "l", "il", "the", "un", "une")

    private fun findKeywords(text: String): List<Keyword> {
        val out = ArrayList<Keyword>()
        for (m in STRONG.findAll(text)) {
            val kw = m.value.lowercase()
            // «code» in a context that names another kind of code: `code postal`, `promo code`, `codice di sconto`…
            if (kw.startsWith("code") || kw.startsWith("codic") || kw.startsWith("codi")) {
                if (wordBefore(text, m.range.first) in QUALIFIER_BEFORE) continue
                if (qualifierAfter(text, m.range.last + 1)) continue
            }
            out += Keyword(m.range.first, m.range.last + 1, strong = true)
        }
        for (m in WEAK.findAll(text)) out += Keyword(m.range.first, m.range.last + 1, strong = false)
        return out
    }

    private val WORD_AFTER = Regex("""^[\s]*([\p{L}']+)""")

    private fun qualifierAfter(text: String, from: Int): Boolean {
        var pos = from
        repeat(3) {
            val m = WORD_AFTER.find(text.substring(pos)) ?: return false
            val word = m.groupValues[1].lowercase().trimEnd('\'')
            if (word in QUALIFIER_AFTER) return true
            if (word !in LINK_WORDS) return false
            pos += m.range.last + 1
        }
        return false
    }

    private fun wordBefore(text: String, end: Int): String? = wordBeforeAt(text, end)?.first

    /** The word ending just before [end] (blanks and dashes skipped) and where it starts. */
    private fun wordBeforeAt(text: String, end: Int): Pair<String, Int>? {
        var i = end
        while (i > 0 && (text[i - 1].isWhitespace() || text[i - 1] in "-–—:")) i--
        val stop = i
        while (i > 0 && (text[i - 1].isLetter() || text[i - 1] == '°' || text[i - 1] == 'º')) i--
        return if (i == stop) null else text.substring(i, stop).lowercase() to i
    }

    // ───────────────────────────── candidates ─────────────────────────────

    private class Candidate(val start: Int, val end: Int, val code: String, val digitsOnly: Boolean, val grouped: Boolean)

    private val DIGITS = Regex("""(?<![\p{L}\p{N}])(\d{3}[-\s]\d{3}|\d{4}[-\s]\d{4}|\d{4,8})(?![\p{L}\p{N}])""")
    private val ALNUM = Regex("""(?<![\p{L}\p{N}])([A-Z0-9]{5,8})(?![\p{L}\p{N}])""")
    private val SHAPE = Regex("""[A-Z0-9]{4,8}""")

    private fun findCandidates(text: String): List<Candidate> {
        val out = ArrayList<Candidate>()
        for (m in DIGITS.findAll(text)) {
            val raw = m.groupValues[1]
            out += Candidate(m.range.first, m.range.last + 1, raw.filter { it.isDigit() }, digitsOnly = true, grouped = raw.any { !it.isDigit() })
        }
        for (m in ALNUM.findAll(text)) {
            val raw = m.groupValues[1]
            if (raw.none { it.isDigit() } || raw.none { it in 'A'..'Z' }) continue
            out += Candidate(m.range.first, m.range.last + 1, raw, digitsOnly = false, grouped = false)
        }
        return out
    }

    // ───────────────────────────── rejection ─────────────────────────────

    private val CURRENCY_BEFORE = Regex("""(?:[€$£¥]|\b(?:eur|usd|gbp|chf)\b\.?)\s*$""", RegexOption.IGNORE_CASE)
    private val UNIT_AFTER = Regex(
        """^\s*(?:[€$£¥%]|(?:eur|euros?|euri|usd|gbp|chf|dollars?|dollari|min|mins|minutes?|minuti|minuto|sec|secs|secondes?|secondi|h|hr|hrs|""" +
            """ore|heures?|hours?|jours?|giorni|days?|km|kg|cm|mm|gb|mb|kb|gg|mois|mesi|months?|ans|anni|years?)(?![\p{L}\p{N}]))""",
        RegexOption.IGNORE_CASE,
    )
    private val BLOCKING_WORD_BEFORE = setOf(
        // orders, shipments, invoices, references
        "ordine", "ordini", "order", "orders", "commande", "commandes", "ordre", "tracking", "track", "suivi", "colis", "spedizione",
        "shipment", "pacco", "parcel", "package", "fattura", "invoice", "facture", "ref", "rif", "riferimento", "reference",
        "référence", "pratica", "ticket", "prenotazione", "booking", "réservation", "reservation", "dossier", "contratto", "contrat",
        "contract", "cliente", "client", "customer", "matricola", "iban", "bic", "id", "n", "nr", "no", "num", "numero", "numéro",
        "number", "nº", "n°", "ndeg",
        // phones and addresses
        "tel", "tél", "telefono", "téléphone", "telephone", "phone", "call", "chiama", "chiamare", "chiamaci", "appelez", "appeler",
        "whatsapp", "fax", "cap", "cp", "zip", "postal", "postale", "via", "rue", "street", "viale", "piazza", "avenue", "boulevard",
    )
    private val COPULAS = setOf("è", "is", "est", "are", "sono", "sont", "was", "era", "etait", "était")

    private fun isRejected(text: String, c: Candidate): Boolean {
        val before = if (c.start > 0) text[c.start - 1] else ' '
        val after = if (c.end < text.length) text[c.end] else ' '
        val beforeBefore = if (c.start > 1) text[c.start - 2] else ' '
        val afterAfter = if (c.end + 1 < text.length) text[c.end + 1] else ' '

        // `+`, `#`, `@`, `_`, `/`, `=`, `?`, `&` in front: phone (`+33`), reference (`#4242`), URL / token.
        if (before in "+#@_/\\=?&~") return true
        if (before == '(' && c.digitsOnly) return true
        // a separator glued to another digit on either side: date, time, decimal, longer or grouped number.
        if (before in "./:,-" && beforeBefore.isDigit()) return true
        if (after in "./:,-" && afterAfter.isDigit()) return true
        // `G-123456`: a lone capital with a dash is Google's own shape and is kept; any other letter-dash prefix is not.
        if (before == '-' && beforeBefore.isLetter()) {
            val lone = c.start < 3 || text[c.start - 3].isWhitespace() || text[c.start - 3] == '('
            if (!lone) return true
        }
        if (after == '.' || after == ',') {
            // `123456.` ends a sentence; `123456.html` / `123456,5` does not.
            if (afterAfter.isLetter() || afterAfter.isDigit()) return true
        }
        if (after == '/' || after == '@') return true
        if (after == '_') return true
        // `+39 345 123456` / `123456 789`: a neighbouring group of 3+ digits makes it a phone or an account number.
        if (c.digitsOnly) {
            val prev = tokenBefore(text, c.start)
            if (prev != null && prev.length >= 3 && prev.all { it.isDigit() }) return true
            val next = tokenAfter(text, c.end)
            if (next != null && next.length >= 3 && next.all { it.isDigit() }) return true
        }

        if (CURRENCY_BEFORE.containsMatchIn(text.substring(maxOf(0, c.start - 6), c.start))) return true
        if (UNIT_AFTER.containsMatchIn(text.substring(c.end, minOf(text.length, c.end + 12)))) return true

        // The words that introduce the number, copulas skipped: «ordine n. 123456», «order #…», «tel. …», «CAP 20121».
        var cursor = c.start
        for (step in 0 until 3) {
            val (w, wStart) = wordBeforeAt(text, cursor) ?: break
            if (w in BLOCKING_WORD_BEFORE) return true
            if (w !in COPULAS) break
            cursor = wStart
        }
        // `n°`/`nº`/`n.` written with the dot or the degree sign right before the number
        if (Regex("""(?i)(?<![\p{L}])n(?:°|º|\.|o\.?|r\.?)\s*$""").containsMatchIn(text.substring(maxOf(0, c.start - 6), c.start))) return true
        return false
    }

    private fun tokenBefore(text: String, start: Int): String? {
        var i = start
        if (i == 0 || !(text[i - 1] == ' ' || text[i - 1] == '-')) return null
        i--
        val end = i
        while (i > 0 && !text[i - 1].isWhitespace() && text[i - 1] != '-') i--
        return if (i == end) null else text.substring(i, end)
    }

    private fun tokenAfter(text: String, end: Int): String? {
        var i = end
        if (i >= text.length || !(text[i] == ' ' || text[i] == '-')) return null
        i++
        val begin = i
        while (i < text.length && !text[i].isWhitespace() && text[i] !in ",;:.!?)-") i++
        return if (i == begin) null else text.substring(begin, i)
    }

    // ───────────────────────────── proximity ─────────────────────────────

    private val ORDER_IN_GAP = Regex(
        """(?i)\b(ordine|order|commande|spedizione|shipment|tracking|suivi|colis|fattura|invoice|facture|prenotazione|booking|r[ée]servation|n°|nº)\b|n°|nº|#""",
    )
    private val ONLY_CONNECTORS = Regex("""^[\s:.\-–—=]*(?:(?:is|est|was|è)(?![\p{L}])[\s:.\-–—=]*)?$""", RegexOption.IGNORE_CASE)

    /** Distance from [c] to the nearest keyword that can vouch for it, or `null` when none can. */
    private fun bestDistance(text: String, c: Candidate, keywords: List<Keyword>): Int? {
        var best: Int? = null
        for (k in keywords) {
            val d = when {
                k.end <= c.start -> {
                    val gap = text.substring(k.end, c.start)
                    val within = if (k.strong) gap.length <= MAX_GAP_BEFORE else ONLY_CONNECTORS.matches(gap)
                    if (!within || ORDER_IN_GAP.containsMatchIn(gap) || hasSentenceBreak(gap)) null
                    else if (isYear(c) && !ONLY_CONNECTORS.matches(gap)) null
                    else if (!c.digitsOnly && !(k.strong && ONLY_CONNECTORS.matches(gap))) null
                    else gap.length
                }
                k.start >= c.end && k.strong && c.digitsOnly -> {
                    val gap = text.substring(c.end, k.start)
                    if (gap.length > MAX_GAP_AFTER || ORDER_IN_GAP.containsMatchIn(gap) || hasSentenceBreak(gap) || isYear(c)) null
                    // «123456 is your verification code» / «123456 est votre code»: a short lead-in, never another number.
                    else if (gap.any { it.isDigit() }) null
                    else gap.length + 1
                }
                else -> null
            }
            if (d != null && (best == null || d < best)) best = d
        }
        return best
    }

    /** A full stop followed by a space and a capital ends the sentence the keyword was in. */
    private fun hasSentenceBreak(gap: String): Boolean = Regex("""[.!?]\s+\p{Lu}""").containsMatchIn(gap)

    private fun isYear(c: Candidate): Boolean =
        c.digitsOnly && !c.grouped && c.code.length == 4 && (c.code.toIntOrNull() ?: 0) in 1900..2100
}
