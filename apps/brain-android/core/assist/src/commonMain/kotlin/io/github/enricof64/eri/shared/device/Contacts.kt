// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

/**
 * Normalizzazione dei nomi: minuscolo, senza accenti (à→a, é→e, ç→c, ß→ss…),
 * apostrofi/trattini/punti → spazio. Scritta a mano perché in commonMain non
 * c'è java.text.Normalizer; copre il latino che serve (IT/FR/ES/DE + qualche
 * cognome dell'Est).
 */
object NameText {
    private val MAP: Map<Char, String> = buildMap {
        fun all(chars: String, to: String) = chars.forEach { put(it, to) }
        all("àáâãäåāăą", "a"); all("çćčĉ", "c"); all("ďđ", "d"); all("èéêëēėęě", "e")
        all("ğĝ", "g"); all("ìíîïīįı", "i"); all("łľĺ", "l"); all("ñńňņ", "n")
        all("òóôõöøōő", "o"); all("ŕř", "r"); all("śšşŝș", "s"); all("ťţț", "t")
        all("ùúûüūůűų", "u"); all("ýÿ", "y"); all("źżž", "z")
        put('æ', "ae"); put('œ', "oe"); put('ß', "ss")
    }

    fun normalize(s: String): String {
        val sb = StringBuilder(s.length)
        for (c in s.lowercase()) {
            when {
                MAP.containsKey(c) -> sb.append(MAP.getValue(c))
                c.isLetterOrDigit() -> sb.append(c)
                else -> sb.append(' ')
            }
        }
        return sb.toString().split(' ').filter { it.isNotEmpty() }.joinToString(" ")
    }

    fun tokens(s: String): List<String> = normalize(s).split(' ').filter { it.isNotEmpty() }

    /** Distanza di Levenshtein, limitata: si ferma appena supera [max]. */
    fun editDistance(a: String, b: String, max: Int = 2): Int {
        if (kotlin.math.abs(a.length - b.length) > max) return max + 1
        var prev = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            val cur = IntArray(b.length + 1)
            cur[0] = i
            var rowMin = cur[0]
            for (j in 1..b.length) {
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                cur[j] = minOf(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
                if (cur[j] < rowMin) rowMin = cur[j]
            }
            if (rowMin > max) return max + 1
            prev = cur
        }
        return prev[b.length]
    }
}

/**
 * Diminutivi e soprannomi comuni (IT/FR): due parole dello stesso gruppo si
 * considerano lo stesso nome. Piccolo di proposito: i soprannomi veri stanno
 * nel campo «Nickname» della rubrica, che l'app legge.
 */
object Nicknames {
    private val GROUPS: List<Set<String>> = listOf(
        setOf("giuseppe", "beppe", "peppe", "pino", "peppino"),
        setOf("francesco", "franco", "checco", "cesco", "ciccio"),
        setOf("francesca", "franci", "fra", "chicca"),
        setOf("alessandro", "alex", "sandro", "ale"),
        setOf("alessandra", "ale", "sandra"),
        setOf("giovanni", "gianni", "vanni"),
        setOf("giovanna", "gianna"),
        setOf("antonio", "toni", "tonino"),
        setOf("salvatore", "toto", "turi"),
        setOf("massimiliano", "max", "massi"),
        setOf("massimo", "max"),
        setOf("federico", "fede"), setOf("federica", "fede"),
        setOf("valentina", "vale"), setOf("valentino", "vale"),
        setOf("elisabetta", "betta", "elisa", "lisa", "eli"),
        setOf("margherita", "marghe"),
        setOf("caterina", "cate"),
        setOf("vincenzo", "enzo"), setOf("lorenzo", "enzo", "lollo"),
        setOf("nicola", "nico"), setOf("nicolas", "nico"),
        setOf("domenico", "mimmo"),
        setOf("luigi", "gigi"),
        setOf("emanuele", "manu", "lele"), setOf("gabriele", "gabri", "lele"),
        setOf("daniele", "dani"), setOf("daniela", "dani"),
        setOf("enrico", "enri", "chicco"),
        setOf("frederic", "fred"),
        setOf("christophe", "chris"), setOf("christine", "chris"),
        setOf("alexandre", "alex"),
        setOf("catherine", "cathy"),
        setOf("sebastien", "seb"),
        setOf("guillaume", "will"),
        setOf("mamma", "mama", "maman", "mamy", "mom"),
        setOf("papa", "babbo", "papy", "dad"),
    )

    private val byWord: Map<String, List<Set<String>>> =
        GROUPS.flatMap { g -> g.map { it to g } }.groupBy({ it.first }, { it.second })

    fun same(a: String, b: String): Boolean = a == b || byWord[a]?.any { b in it } == true
}

/** Un contatto della rubrica, ridotto a ciò che serve per riconoscerlo. */
data class ContactCandidate(
    val id: String,
    val name: String,
    val nicknames: List<String> = emptyList(),
    val starred: Boolean = false,
)

sealed class ContactResolution {
    data class Found(val contact: ContactCandidate) : ContactResolution()
    /** Più contatti ugualmente plausibili: il modello deve chiedere quale. */
    data class Ambiguous(val candidates: List<ContactCandidate>) : ContactResolution()
    data object NotFound : ContactResolution()
}

/**
 * Riconosce il contatto da un nome detto a voce: «Bob» trova «Bob
 * Rossi», «bob rossi» trova «Bob Rossi», «Beppe» trova «Giuseppe
 * Verdi», «Ánna» trova «Anna». Con due «Bob» non sceglie: [ContactResolution.Ambiguous].
 */
object ContactMatcher {
    /** Parole di cortesia che il modello lascia a volte davanti al nome. */
    private val STOP = setOf("a", "ad", "al", "alla", "allo", "per", "il", "la", "lo", "di", "da", "mia", "mio", "my", "to", "le", "au", "aux")

    fun queryTokens(query: String): List<String> = NameText.tokens(query).let { t ->
        val kept = t.filterNot { it in STOP }
        kept.ifEmpty { t }
    }

    /** 0 = non c'entra; più alto = più sicuro. */
    fun score(query: String, c: ContactCandidate): Int {
        val q = queryTokens(query)
        if (q.isEmpty()) return 0
        val qn = q.joinToString(" ")
        val name = NameText.tokens(c.name)
        if (name.joinToString(" ") == qn) return 100
        val raw = NameText.normalize(query)
        if (c.nicknames.any { NameText.normalize(it).let { n -> n == qn || n == raw } }) return 95
        if (name.isEmpty()) return 0
        fun every(m: (String, String) -> Boolean) = q.all { qt -> name.any { nt -> m(qt, nt) } }
        return when {
            every { a, b -> a == b } -> if (q.size == name.size) 92 else 90
            every { a, b -> a.length >= 2 && b.startsWith(a) } -> 80
            every { a, b -> Nicknames.same(a, b) } -> 70
            every { a, b -> a.length >= 4 && NameText.editDistance(a, b, typos(a)) <= typos(a) } -> 60
            else -> 0
        }
    }

    /** Errori di battitura/trascrizione tollerati: uno per le parole corte, due per le lunghe. */
    private fun typos(word: String) = if (word.length >= 7) 2 else 1

    fun resolve(query: String, contacts: List<ContactCandidate>, maxCandidates: Int = 5): ContactResolution {
        val scored = contacts.map { it to score(query, it) }.filter { it.second > 0 }
            .sortedWith(compareByDescending<Pair<ContactCandidate, Int>> { it.second }.thenBy { it.first.name })
        if (scored.isEmpty()) return ContactResolution.NotFound
        val top = scored.first().second
        val best = scored.filter { it.second == top }.map { it.first }
        // Doppioni della stessa persona (stesso nome in due account): conta il nome, non l'id.
        val distinct = best.distinctBy { NameText.normalize(it.name) }
        if (distinct.size == 1) return ContactResolution.Found(best.first())
        val starred = best.filter { it.starred }
        if (starred.size == 1) return ContactResolution.Found(starred.first())
        return ContactResolution.Ambiguous(scored.map { it.first }.take(maxCandidates))
    }
}

/** Numeri di telefono: riconoscere un numero detto/scritto e confrontarne due. */
object PhoneNumbers {
    private val CHARS = Regex("[\\s().\\-/]")

    /** «+33 6 39 98 00 02», «06.39.98.00.02», «3471234567» sì; «Bob 2» no. */
    fun looksLikeNumber(s: String): Boolean {
        val t = s.trim().replace(CHARS, "")
        return Regex("^\\+?\\d{3,15}$").matches(t)
    }

    /** Solo cifre e il «+» iniziale. */
    fun clean(s: String): String {
        val t = s.trim()
        val digits = t.filter { it.isDigit() }
        return if (t.startsWith("+") || t.startsWith("00")) "+" + digits.removePrefix(if (t.startsWith("00")) "00" else "") else digits
    }

    /** Stesso numero anche se uno ha il prefisso internazionale e l'altro no (ultime 9 cifre). */
    fun same(a: String, b: String): Boolean {
        val x = a.filter { it.isDigit() }; val y = b.filter { it.isDigit() }
        if (x.isEmpty() || y.isEmpty()) return false
        val n = minOf(9, x.length, y.length)
        return x.takeLast(n) == y.takeLast(n)
    }
}

/** Un numero della rubrica con la sua etichetta («Cellulare», «Lavoro»…). */
data class LabeledNumber(val number: String, val label: String?, val mobile: Boolean = false, val primary: Boolean = false)

/** Quale numero usare per SMS/chiamate: il predefinito, poi il cellulare, poi il primo. */
fun pickNumber(numbers: List<LabeledNumber>): LabeledNumber? =
    numbers.firstOrNull { it.primary } ?: numbers.firstOrNull { it.mobile } ?: numbers.firstOrNull()

/** Toglie i doppioni (stesso numero scritto in due modi, tipico dei contatti sincronizzati). */
fun dedupeNumbers(numbers: List<LabeledNumber>): List<LabeledNumber> {
    val out = mutableListOf<LabeledNumber>()
    for (n in numbers) {
        val i = out.indexOfFirst { PhoneNumbers.same(it.number, n.number) }
        if (i < 0) { out += n; continue }
        // Doppione: si tiene la voce «migliore» (predefinita, poi cellulare) con i segni di entrambe.
        val old = out[i]
        val better = (n.primary && !old.primary) || (n.mobile && !old.mobile && !old.primary)
        out[i] = (if (better) n else old).copy(primary = old.primary || n.primary, mobile = old.mobile || n.mobile)
    }
    return out
}
