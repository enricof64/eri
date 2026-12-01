// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

/*
 * SPEC §175: «portami da mamma», «mettimi Waze per andare da Anna», «dai
 * miei». `navigate` accepts a person as destination and looks them up in the
 * phone's contacts: name, nickname and the «Relation» field (mother, father,
 * sister… or a custom label). One address → straight to the map; several or
 * several people → ERI asks which, and the model calls `navigate` again with
 * `which`. Everything is read on the phone: the server only reads the names,
 * the address labels and the cities it needs to ask, never the street.
 */

/** ContactsContract.CommonDataKinds.Relation types (the Android ints are mapped in androidMain). */
enum class Relation { MOTHER, FATHER, PARENT, BROTHER, SISTER, SPOUSE, PARTNER, DOMESTIC_PARTNER, CHILD, FRIEND, RELATIVE, MANAGER, ASSISTANT, REFERRED_BY, CUSTOM }

/**
 * A «Relation» row: on contact [ownerId] (null = the phone owner's own
 * profile), «[relation]/[label] is [name]». A row with no name means the
 * contact itself (e.g. the contact «Anna» with the relation «Mother»).
 */
data class RelationEntry(val ownerId: String?, val relation: Relation, val label: String? = null, val name: String? = null)

enum class AddressKind { HOME, WORK, OTHER, CUSTOM }

/** A StructuredPostal address: [label] as Android shows it («Casa», «Lavoro», a custom one). */
data class PostalAddress(val formatted: String, val kind: AddressKind = AddressKind.OTHER, val label: String? = null, val city: String? = null)

/** The phone's contacts, read only on the phone. Fake in the tests. */
interface ContactDirectory {
    fun candidates(): List<ContactCandidate>
    fun relations(): List<RelationEntry>
    fun addresses(contactId: String): List<PostalAddress>
}

/** Kinship words (IT/FR/EN, normalized) → the relation types they mean. */
object Kinship {
    private val PARENTS = setOf(Relation.MOTHER, Relation.FATHER, Relation.PARENT)
    private val COUPLE = setOf(Relation.SPOUSE, Relation.PARTNER, Relation.DOMESTIC_PARTNER)

    val WORDS: Map<Set<Relation>, Set<String>> = linkedMapOf(
        setOf(Relation.MOTHER) to setOf("mamma", "mama", "mami", "mammina", "madre", "mamy", "maman", "mere", "mom", "mum", "mommy", "mummy", "mother"),
        setOf(Relation.FATHER) to setOf("papa", "babbo", "padre", "papy", "pere", "dad", "daddy", "father"),
        PARENTS to setOf("miei", "i miei", "genitori", "i genitori", "miei genitori", "genitore", "parents", "mes parents", "parent", "folks", "my folks", "my parents"),
        setOf(Relation.BROTHER) to setOf("fratello", "fratellino", "frere", "brother", "bro"),
        setOf(Relation.SISTER) to setOf("sorella", "sorellina", "soeur", "sister", "sis"),
        COUPLE to setOf(
            "moglie", "marito", "sposa", "sposo", "coniuge", "compagna", "compagno", "fidanzata", "fidanzato", "partner",
            "femme", "mari", "epouse", "epoux", "conjoint", "conjointe", "copain", "copine", "wife", "husband", "spouse", "girlfriend", "boyfriend",
        ),
        setOf(Relation.CHILD) to setOf("figlio", "figlia", "fils", "fille", "son", "daughter"),
    )

    /** The relation types [phrase] names, or empty. */
    fun kinds(phrase: String): Set<Relation> {
        val p = NameText.normalize(phrase)
        return WORDS.entries.firstOrNull { p in it.value }?.key.orEmpty()
    }

    /** The words of every group inside [kinds]: «dai miei» also finds a contact called «Mamma». */
    fun wordsFor(kinds: Set<Relation>): Set<String> = WORDS.filterKeys { k -> k.all { it in kinds } }.values.flatten().toSet()
}

/** What the destination says about a person. */
data class PersonQuery(
    /** The name or kinship word, without «da», «a casa di», «mia»… */
    val text: String,
    val kinds: Set<Relation>,
    /** «a casa di», «chez», a kinship word: surely a person (else «da Ikea» is a shop). */
    val strong: Boolean,
    /** Any cue at all («da Anna»): a contact is likely meant. */
    val cue: Boolean,
)

object PersonQueries {
    private val STRONG = listOf("a casa di", "a casa del", "a casa della", "a casa dei", "a casa delle", "a casa degli",
        "casa di", "casa del", "casa della", "casa dei", "casa delle", "casa degli", "chez")
    /** «da» is for people (and shops): a contact is likely, not sure. */
    private val WEAK = listOf("da", "dal", "dalla", "dallo", "dai", "dagli", "dalle", "at")
    /** Place prepositions: stripped, but they say nothing about a person («a Roma»). */
    private val NEUTRAL = listOf("to", "verso", "vers", "a", "al", "alla", "au", "aux")
    private val POSSESSIVE = setOf("mia", "mio", "mie", "la", "il", "lo", "le", "my", "ma", "mon", "our", "nostra", "nostro", "nostri", "the")
    private val SUFFIX = listOf("s place", "s house", "s home", "place", "house", "s")

    private fun stripPrefix(t: String, prefixes: List<String>): String? =
        prefixes.sortedByDescending { it.length }.firstOrNull { t.startsWith("$it ") }?.let { t.removePrefix("$it ").trim() }

    fun parse(destination: String): PersonQuery? {
        var t = NameText.normalize(destination)
        if (t.isEmpty()) return null
        var strong = false
        var cue = false
        stripPrefix(t, NEUTRAL)?.let { t = it }
        stripPrefix(t, STRONG)?.let { t = it; strong = true; cue = true } ?: stripPrefix(t, WEAK)?.let { t = it; cue = true }
        SUFFIX.firstOrNull { t.endsWith(" $it") }?.let { t = t.removeSuffix(" $it").trim(); cue = true }
        if (t.isEmpty()) return null
        // «dai miei», «chez mes parents»: the whole phrase first, then without «mia/my/ma»
        Kinship.kinds(t).takeIf { it.isNotEmpty() }?.let { return PersonQuery(t, it, true, true) }
        val words = t.split(' ')
        val rest = if (words.size > 1 && words.first() in POSSESSIVE) words.drop(1).joinToString(" ") else t
        Kinship.kinds(rest).takeIf { it.isNotEmpty() }?.let { return PersonQuery(rest, it, true, true) }
        return PersonQuery(rest, emptySet(), strong, cue)
    }
}

/** What `navigate` does with a destination. */
sealed class NavPlan {
    /** [query] goes to the map app only (on the phone); [display] is what ERI may say. */
    data class Go(val query: String, val display: String) : NavPlan()
    /** Open the contact card on the phone (`which = contact`). */
    data class OpenContact(val contactId: String, val name: String) : NavPlan()
    data class Fail(val result: DeviceToolResult) : NavPlan()
}

object ContactNavigation {
    /** `which` words that are not an address choice. */
    private val MAP_WORDS = setOf("map", "mappa", "carte", "search", "cerca", "nome")
    private val CONTACT_WORDS = setOf("contact", "contatto", "apri contatto", "open contact", "scheda")
    private val HOME_WORDS = setOf("casa", "home", "maison", "domicile", "abitazione", "residenza")
    private val WORK_WORDS = setOf("lavoro", "ufficio", "work", "office", "bureau", "travail", "boulot")
    private val OTHER_WORDS = setOf("altro", "altra", "other", "autre")
    private val KIND_WORDS = mapOf(AddressKind.HOME to HOME_WORDS, AddressKind.WORK to WORK_WORDS, AddressKind.OTHER to OTHER_WORDS)
    private val ORDINALS = listOf(
        setOf("prima", "primo", "first", "premiere", "premier", "1"),
        setOf("seconda", "secondo", "second", "deuxieme", "seconde", "2"),
        setOf("terza", "terzo", "third", "troisieme", "3"),
    )
    private val LAST = setOf("ultima", "ultimo", "last", "derniere", "dernier")
    private val FILLER = setOf("quella", "quello", "di", "a", "in", "the", "one", "at", "la", "il", "da", "celle", "de", "du", "va", "bene", "si")

    /**
     * The whole decision, without Android. [directory] null = no contacts
     * permission. [missingPlace] = what to say when «casa»/«lavoro» is empty.
     */
    fun plan(
        destination: String,
        which: String?,
        places: Map<String, String>,
        directory: ContactDirectory?,
        missingPlace: (String) -> String,
    ): NavPlan {
        val dest = destination.trim()
        // «casa» and «lavoro» stay the app's named places
        when (val t = Navigation.resolve(dest, places)) {
            is Navigation.Target.MissingPlace -> return NavPlan.Fail(DeviceErrors.result(DeviceErrors.NOT_FOUND, missingPlace(t.key)))
            is Navigation.Target.Address -> if (t.placeName != null) return NavPlan.Go(t.query, t.placeName)
        }
        val plain = NavPlan.Go(dest, dest)
        val pq = PersonQueries.parse(dest) ?: return plain
        if (directory == null) {
            return when {
                pq.strong -> NavPlan.Fail(DeviceErrors.permissionRequired(DevicePermission.CONTACTS))
                pq.cue -> NavPlan.Go(pq.text, pq.text)
                else -> plain
            }
        }
        val all = directory.candidates()
        val people = people(pq, all, directory)
        if (people.isEmpty()) {
            return when {
                pq.kinds.isNotEmpty() -> NavPlan.Fail(DeviceErrors.result(
                    DeviceErrors.NOT_FOUND,
                    "no contact on the phone is marked as «${pq.text}». Ask the user for the address; to make it work next time, " +
                        "they add the relationship («${pq.text}») or the nickname to that contact in the phone's Contacts app.",
                ))
                pq.strong -> NavPlan.Fail(DeviceErrors.result(
                    DeviceErrors.NOT_FOUND, "no contact «${pq.text}» on the phone. Ask the user for the address or the full name.",
                ))
                // «da Ikea», «dal meccanico»: a place, searched on the map
                pq.cue -> NavPlan.Go(pq.text, pq.text)
                else -> plain
            }
        }
        // Without any cue only a sure match counts, and only if it has an address («Roma» stays a city)
        if (!pq.cue && pq.kinds.isEmpty()) {
            val sure = people.filter { ContactMatcher.score(pq.text, it) >= 92 }
            if (sure.size != 1 || directory.addresses(sure.first().id).isEmpty()) return plain
            return forContact(sure.first(), which, directory)
        }
        if (people.size == 1) return forContact(people.first(), which, directory)
        // Several people: the one named in `which`, or the same single address for all («dai miei»)
        pickPerson(which, people, all, directory)?.let { return forContact(it, null, directory) }
        val shared = people.flatMap { directory.addresses(it.id) }.distinctBy { NameText.normalize(it.formatted) }
        if (shared.size == 1 && people.all { directory.addresses(it.id).isNotEmpty() }) {
            return NavPlan.Go(shared.first().formatted, people.joinToString(" e ") { it.name } + " (" + describe(shared.first()) + ")")
        }
        val names = people.joinToString("; ") { it.name }
        return NavPlan.Fail(DeviceErrors.result(
            DeviceErrors.AMBIGUOUS,
            "several contacts for «${pq.text}»: $names. Ask the user which one (short list), then call navigate again " +
                "with the same destination and which=<the name they say>.",
        ))
    }

    /** The contacts [pq] means: relation rows, names and nicknames. Distinct people, stable order. */
    fun people(pq: PersonQuery, all: List<ContactCandidate>, directory: ContactDirectory): List<ContactCandidate> {
        val byId = all.associateBy { it.id }
        val out = LinkedHashMap<String, ContactCandidate>()
        fun add(c: ContactCandidate?) { if (c != null && c.id !in out) out[c.id] = c }
        val phrase = NameText.normalize(pq.text)
        val words = Kinship.wordsFor(pq.kinds) + phrase
        for (r in directory.relations()) {
            val label = r.label?.let { NameText.normalize(it) }
            val hit = r.relation in pq.kinds || (label != null && label.isNotEmpty() && label in words)
            if (!hit) continue
            val name = r.name?.trim().orEmpty()
            if (name.isEmpty()) { add(r.ownerId?.let { byId[it] }); continue }
            when (val m = ContactMatcher.resolve(name, all)) {
                is ContactResolution.Found -> add(m.contact)
                is ContactResolution.Ambiguous -> {
                    val top = m.candidates.maxOf { ContactMatcher.score(name, it) }
                    m.candidates.filter { ContactMatcher.score(name, it) == top }.forEach { add(it) }
                }
                ContactResolution.NotFound -> Unit
            }
        }
        if (pq.kinds.isNotEmpty()) {
            // a contact called «Mamma», «Mamma Anna» or with the nickname «mamma»
            all.filter { c -> words.any { w -> ContactMatcher.score(w, c) >= 90 } }.forEach { add(it) }
        } else {
            when (val m = ContactMatcher.resolve(pq.text, all)) {
                is ContactResolution.Found -> add(m.contact)
                is ContactResolution.Ambiguous -> {
                    val top = m.candidates.maxOf { ContactMatcher.score(pq.text, it) }
                    m.candidates.filter { ContactMatcher.score(pq.text, it) == top }.forEach { add(it) }
                }
                ContactResolution.NotFound -> Unit
            }
        }
        // the same person in two accounts counts once
        return out.values.distinctBy { NameText.normalize(it.name) }
    }

    private fun pickPerson(which: String?, people: List<ContactCandidate>, all: List<ContactCandidate>, directory: ContactDirectory): ContactCandidate? {
        val w = which?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val kinds = Kinship.kinds(PersonQueries.parse(w)?.text ?: w)
        if (kinds.isNotEmpty()) {
            val ids = people(PersonQuery(w, kinds, true, true), all, directory).map { it.id }.toSet()
            people.filter { it.id in ids }.singleOrNull()?.let { return it }
        }
        return (ContactMatcher.resolve(w, people) as? ContactResolution.Found)?.contact
            ?: pickIndex(w, people.size)?.let { people[it] }
    }

    private fun forContact(c: ContactCandidate, which: String?, directory: ContactDirectory): NavPlan {
        val w = which?.let { NameText.normalize(it) }.orEmpty()
        if (w in CONTACT_WORDS) return NavPlan.OpenContact(c.id, c.name)
        if (w in MAP_WORDS) return NavPlan.Go(c.name, c.name)
        val list = directory.addresses(c.id).filter { it.formatted.isNotBlank() }.distinctBy { NameText.normalize(it.formatted) }
        return when {
            list.isEmpty() -> NavPlan.Fail(DeviceErrors.result(
                DeviceErrors.NOT_FOUND,
                "${c.name} has no address in the phone's contacts. Tell the user and offer to search the name on the map " +
                    "(navigate again with which=map) or to open the contact (which=contact), or ask for the address.",
            ))
            list.size == 1 -> go(c, list.first())
            else -> pickAddress(which, list)?.let { go(c, it) } ?: NavPlan.Fail(DeviceErrors.result(
                DeviceErrors.AMBIGUOUS,
                "${c.name} has ${list.size} addresses: ${labels(list).joinToString("; ")}. Ask the user which one " +
                    "(by label or city), then call navigate again with the same destination and which=<their answer>.",
            ))
        }
    }

    private fun go(c: ContactCandidate, a: PostalAddress) = NavPlan.Go(a.formatted, "${c.name} (${describe(a)})")

    /** «casa, Borgoverde»: what ERI may say. Never the street. */
    fun describe(a: PostalAddress): String = listOfNotNull(label(a), a.city?.trim()?.takeIf { it.isNotEmpty() }).joinToString(", ")

    private fun label(a: PostalAddress): String = a.label?.trim()?.takeIf { it.isNotEmpty() }?.lowercase() ?: when (a.kind) {
        AddressKind.HOME -> "casa"
        AddressKind.WORK -> "lavoro"
        else -> "altro"
    }

    /** The options as said to the model; when two would read the same, the street tells them apart. */
    private fun labels(list: List<PostalAddress>): List<String> {
        val plain = list.map { describe(it) }
        return list.mapIndexed { i, a -> if (plain.count { it == plain[i] } > 1) "${plain[i]} (${a.formatted.replace('\n', ' ')})" else plain[i] }
    }

    /** The address [which] names: a label/kind («casa», «lavoro»), an ordinal («la seconda»), a city or a word of the address. */
    fun pickAddress(which: String?, list: List<PostalAddress>): PostalAddress? {
        val w = which?.let { NameText.normalize(it) }?.takeIf { it.isNotEmpty() } ?: return null
        val tokens = w.split(' ').filter { it !in FILLER }.ifEmpty { w.split(' ') }
        fun unique(pred: (PostalAddress) -> Boolean) = list.filter(pred).singleOrNull()
        val kind = when {
            tokens.any { it in HOME_WORDS } -> AddressKind.HOME
            tokens.any { it in WORK_WORDS } -> AddressKind.WORK
            tokens.any { it in OTHER_WORDS } -> AddressKind.OTHER
            else -> null
        }
        // a custom label equal to the answer («dalla nonna» → «Nonna»), then the kind
        unique { a -> a.label?.let { NameText.normalize(it) } == tokens.joinToString(" ") }?.let { return it }
        if (kind != null) {
            val kindWords = KIND_WORDS.getValue(kind)
            unique { a -> a.kind == kind || NameText.normalize(label(a)) in kindWords }?.let { return it }
        }
        pickIndex(w, list.size)?.let { return list[it] }
        unique { a -> a.city?.let { c -> NameText.normalize(c).let { cn -> cn == tokens.joinToString(" ") || cn in tokens } } == true }?.let { return it }
        return unique { a ->
            val words = NameText.tokens(a.formatted) + NameText.tokens(a.label.orEmpty())
            tokens.all { t -> t.length >= 3 && words.any { it == t } }
        }
    }

    private fun pickIndex(which: String, size: Int): Int? {
        val tokens = NameText.tokens(which)
        if (tokens.any { it in LAST }) return size - 1
        val i = ORDINALS.indexOfFirst { set -> tokens.any { it in set } }
        return i.takeIf { it in 0 until size }
    }
}
