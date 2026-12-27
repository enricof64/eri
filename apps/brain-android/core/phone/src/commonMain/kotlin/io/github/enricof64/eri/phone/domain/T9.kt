// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlin.jvm.JvmName

/** A contact as the dialer sees it: only what the phone's address book holds. */
data class PhoneContact(
    val id: Long,
    val name: String,
    val numbers: List<String>,
    val starred: Boolean = false,
    val photoUri: String? = null,
    /** The address book's Nickname field (vCard NICKNAME): typing it finds the contact like the name does. */
    val nickname: String? = null,
)

/** Where a T9 query matched, for the highlight: [nameRange] in the name, or [number] + [numberRange]. */
data class T9Hit(
    val contact: PhoneContact,
    val score: Int,
    val nameRange: IntRange? = null,
    val number: String? = null,
    val numberRange: IntRange? = null,
)

/**
 * Smart dialling (T9) on the keypad: «627» finds «Marco», «MR» (6 7) finds
 * «Mario Rossi», and digits also match inside the numbers. Accents are folded
 * (é → e, ç → c), as the Italian/French address books need. Pure, unit-tested.
 */
object T9 {
    private val KEYS = mapOf(
        '2' to "abc", '3' to "def", '4' to "ghi", '5' to "jkl",
        '6' to "mno", '7' to "pqrs", '8' to "tuv", '9' to "wxyz",
    )
    private val LETTER_TO_KEY: Map<Char, Char> = KEYS.flatMap { (k, v) -> v.map { it to k } }.toMap()

    /** Lowercase, accents and other marks removed. */
    fun fold(s: String): String = foldAccents(s)

    /** ASCII fast path: the key of 'a'..'z' without Normalizer (this runs for every character of every contact). */
    private val ASCII = CharArray(128).also { t -> LETTER_TO_KEY.forEach { (l, k) -> t[l.code] = k; t[l.uppercaseChar().code] = k } }

    /** The key of one character: letters → 2..9, digits stay, anything else → null. */
    fun key(c: Char): Char? = when {
        c in '0'..'9' -> c
        c.code < 128 -> ASCII[c.code].takeIf { it != '\u0000' }
        !c.isLetter() -> null
        else -> LETTER_TO_KEY[fold(c.toString()).firstOrNull() ?: return null]
    }

    /** The keypad letters under a digit, for the keys' captions. */
    fun letters(digit: Char): String = KEYS[digit].orEmpty()

    internal data class Word(val start: Int, val keys: String)

    /** The words of [name] with their start offset and key sequence (one key per char, so offsets line up). */
    internal fun words(name: String): List<Word> {
        val out = ArrayList<Word>()
        var i = 0
        while (i < name.length) {
            while (i < name.length && key(name[i]) == null) i++
            val start = i
            val sb = StringBuilder()
            while (i < name.length) {
                val k = key(name[i]) ?: break
                sb.append(k); i++
            }
            if (sb.isNotEmpty()) out += Word(start, sb.toString())
        }
        return out
    }

    /**
     * How well [query] (digits) matches [c], or null. Best first:
     * a word starts with it (1000, earlier words higher) > it spans consecutive
     * words from a word start (800) > initials (600) > a number starts with it
     * (400) > a number contains it (200). Single-digit queries only match word
     * starts and numbers, so «2» does not list every contact with an «a».
     */
    fun match(query: String, c: PhoneContact): T9Hit? = match(query.filter { it in '0'..'9' }, Indexed.of(c))

    /** A contact with its keys computed once (when the address book loads), so a key press only compares strings. */
    class Indexed private constructor(
        val contact: PhoneContact, internal val words: List<Word>, internal val initials: String, internal val digits: List<String>,
        internal val nickWords: List<Word>,
    ) {
        companion object {
            fun of(c: PhoneContact): Indexed {
                val ws = words(c.name)
                return Indexed(c, ws, ws.joinToString("") { it.keys.take(1) }, c.numbers.map { n -> n.filter { it in '0'..'9' } },
                    c.nickname?.let { words(it) }.orEmpty())
            }
        }
    }

    fun index(contacts: List<PhoneContact>): List<Indexed> = contacts.map { Indexed.of(it) }

    internal fun match(q: String, ix: Indexed): T9Hit? {
        if (q.isEmpty()) return null
        val c = ix.contact
        val ws = ix.words
        ws.forEachIndexed { i, w ->
            if (w.keys.startsWith(q)) return T9Hit(c, 1000 - i, w.start until w.start + q.length)
        }
        if (q.length > 1) {
            // across words: «mariar» = «Maria R…» (the dialer's «joined» match)
            for (i in ws.indices) {
                var rest = q
                var j = i
                var end = ws[i].start
                while (rest.isNotEmpty() && j < ws.size) {
                    val w = ws[j]
                    val n = commonPrefix(w.keys, rest)
                    if (n == 0) break
                    end = w.start + n
                    rest = rest.drop(n)
                    if (n < w.keys.length) break
                    j++
                }
                if (rest.isEmpty() && j > i) return T9Hit(c, 800 - i, ws[i].start until end)
            }
            if (ix.initials.startsWith(q)) return T9Hit(c, 600)
        }
        // the nickname answers like a name word (no highlight: the range would point into the other string)
        ix.nickWords.forEachIndexed { i, w ->
            if (w.keys.startsWith(q)) return T9Hit(c, 950 - i)
        }
        var best: T9Hit? = null
        for ((k, n) in c.numbers.withIndex()) {
            val at = ix.digits[k].indexOf(q)
            if (at < 0) continue
            val score = if (at == 0) 400 else 200
            if (best == null || score > best.score) best = T9Hit(c, score, number = n, numberRange = at until at + q.length)
        }
        return best
    }

    private fun commonPrefix(a: String, b: String): Int {
        var n = 0
        while (n < a.length && n < b.length && a[n] == b[n]) n++
        return n
    }

    /** Every contact that matches, best first, then by name. */
    fun search(query: String, contacts: List<PhoneContact>, limit: Int = 30): List<T9Hit> = search(query, index(contacts), limit)

    /** On a prebuilt [index]: what the keypad runs, off the main thread, at every key press. */
    @JvmName("searchIndexed")
    fun search(query: String, index: List<Indexed>, limit: Int = 30): List<T9Hit> {
        val q = query.filter { it in '0'..'9' }
        if (q.isEmpty()) return emptyList()
        return index.mapNotNull { match(q, it) }
            .sortedWith(compareByDescending<T9Hit> { it.score }.thenBy { it.contact.name.lowercase() })
            .take(limit)
    }

    /** The Contacts tab's text search: every word of [query] is the prefix of some word of the name, or digits in a number. */
    fun textSearch(query: String, contacts: List<PhoneContact>): List<PhoneContact> {
        val parts = fold(query).split(' ').filter { it.isNotBlank() }
        if (parts.isEmpty()) return contacts
        return contacts.filter { c ->
            val names = fold(c.name + " " + c.nickname.orEmpty()).split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }
            parts.all { p ->
                names.any { it.startsWith(p) } ||
                    (p.all { it.isDigit() } && c.numbers.any { it.filter(Char::isDigit).contains(p) })
            }
        }
    }
}

/**
 * The keypad's search pipeline (SPEC §189.12): the index is built once per address book on
 * [work], each [query] only writes a StateFlow, and `collectLatest` cancels the previous
 * search. Kept out of the ViewModel so it is tested with a test dispatcher.
 */
class T9Search(
    private val scope: kotlinx.coroutines.CoroutineScope,
    private val work: kotlinx.coroutines.CoroutineDispatcher = kotlinx.coroutines.Dispatchers.Default,
) {
    private val q = kotlinx.coroutines.flow.MutableStateFlow("")
    private val ix = kotlinx.coroutines.flow.MutableStateFlow<List<T9.Indexed>>(emptyList())
    private val _hits = kotlinx.coroutines.flow.MutableStateFlow<List<T9Hit>>(emptyList())
    val hits: kotlinx.coroutines.flow.StateFlow<List<T9Hit>> = _hits
    val hasIndex: Boolean get() = ix.value.isNotEmpty()

    fun query(number: String) { q.value = number }

    suspend fun index(contacts: List<PhoneContact>) {
        ix.value = kotlinx.coroutines.withContext(work) { T9.index(contacts) }
    }

    fun start(): kotlinx.coroutines.Job = scope.launch {
        kotlinx.coroutines.flow.combine(q, ix) { a, b -> a to b }.collectLatest { (query, index) ->
            _hits.value = if (query.isEmpty()) emptyList() else kotlinx.coroutines.withContext(work) { T9.search(query, index) }
        }
    }
}
