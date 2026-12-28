// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/**
 * Who the person page can open: the contacts of the server's list (`GET /v1/app/contacts`, the id is the person's id) and the
 * possible duplicates among them. The page is NOT an address book: this is a search that leads to a person, and a finder that never
 * merges by itself. Port of `eri-brain-dashboard/js/people/duplicates.js` (same reasons, same order); fictional data in the tests.
 */
object PeopleDirectory {
    data class Person(
        val id: Long,
        val name: String,
        val firstName: String? = null,
        val lastName: String? = null,
        val nickname: String? = null,
        val job: String? = null,
        val company: String? = null,
        val description: String? = null,
    ) {
        val subtitle: String get() = listOfNotNull(job, company).filter { it.isNotBlank() }.joinToString(" · ")
    }

    fun people(e: JsonElement?): List<Person> {
        val rows: JsonArray = when (e) {
            is JsonArray -> e
            is JsonObject -> (e["contacts"] ?: e["results"]).arr()
            else -> JsonArray(emptyList())
        }
        return rows.mapNotNull { r ->
            val x = r.obj() ?: return@mapNotNull null
            val id = x.lng("id") ?: return@mapNotNull null
            val first = x.str("first_name"); val last = x.str("last_name")
            val name = x.str("complete_name") ?: x.str("name") ?: listOfNotNull(first, last).joinToString(" ").ifBlank { "#$id" }
            Person(id, name, first, last, x.str("nickname"), x.str("job"), x.str("company"), x.str("description"))
        }
    }

    /** The last nine digits of a number's key, per contact id, from the caller index (`entries[].key`, `contact_id`). */
    fun phoneKeys(e: JsonElement?): List<Pair<Long, String>> = e.obj()?.get("entries").arr().mapNotNull { r ->
        val x = r.obj() ?: return@mapNotNull null
        val id = x.lng("contact_id") ?: return@mapNotNull null
        val key = x.str("key")?.takeIf { it.length >= 7 } ?: return@mapNotNull null
        id to key
    }

    /** Case, accents and order do not matter in a name; a nickname is a name. */
    internal fun fold(s: String?): String = buildString {
        for (ch in (s ?: "").lowercase()) append(when (ch) {
            'à', 'á', 'â', 'ä', 'ã', 'å' -> 'a'; 'è', 'é', 'ê', 'ë' -> 'e'; 'ì', 'í', 'î', 'ï' -> 'i'
            'ò', 'ó', 'ô', 'ö', 'õ' -> 'o'; 'ù', 'ú', 'û', 'ü' -> 'u'; 'ç' -> 'c'; 'ñ' -> 'n'; else -> ch
        })
    }

    internal fun words(s: String?): List<String> = fold(s).split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }

    private fun nameKey(p: Person) = words(p.name).sorted().joinToString(" ")

    /** The search of the page: every word of the query is in the name, job, company or description (accents and case ignored). */
    fun filter(list: List<Person>, query: String): List<Person> {
        val q = words(query)
        if (q.isEmpty()) return list
        return list.filter { p ->
            val hay = fold(listOf(p.name, p.nickname, p.job, p.company, p.description).joinToString(" "))
            q.all { it in hay }
        }
    }

    enum class Reason { SAME_PHONE, SAME_NAME, NICKNAME_NAME }
    data class Group(val members: List<Person>, val reasons: List<Reason>)

    /** How much a card says: the card that says most is the default survivor of a merge. */
    fun richness(p: Person): Double =
        words(p.name).size * 2.0 + (if (p.lastName.isNullOrBlank()) 0 else 2) + (if (p.job.isNullOrBlank()) 0 else 1) +
            (if (p.company.isNullOrBlank()) 0 else 1) + (if (p.description.isNullOrBlank()) 0 else 1) + (if (p.nickname.isNullOrBlank()) 0.0 else 0.5)

    /** Groups of people who look like the same person, strongest reason first. Nothing is ever merged from here: a person looks, picks, confirms. */
    fun duplicates(people: List<Person>, phones: List<Pair<Long, String>> = emptyList()): List<Group> {
        val byId = people.associateBy { it.id }
        val parent = HashMap<Long, Long>().apply { people.forEach { put(it.id, it.id) } }
        fun find(x: Long): Long { var a = x; while (parent[a] != a) { parent[a] = parent[parent[a]!!]!!; a = parent[a]!! }; return a }
        val pairs = HashMap<Pair<Long, Long>, MutableSet<Reason>>()
        fun link(a: Long, b: Long, why: Reason) {
            if (a == b || a !in byId || b !in byId) return
            pairs.getOrPut(minOf(a, b) to maxOf(a, b)) { mutableSetOf() }.add(why)
            parent[find(a)] = find(b)
        }
        val byName = HashMap<String, MutableList<Long>>()
        for (p in people) { val k = nameKey(p); if (k.isNotEmpty()) byName.getOrPut(k) { mutableListOf() }.add(p.id) }
        for (ids in byName.values) for (i in 1 until ids.size) link(ids[0], ids[i], Reason.SAME_NAME)
        val byPhone = HashMap<String, MutableSet<Long>>()
        for ((id, key) in phones) if (id in byId) byPhone.getOrPut(key) { mutableSetOf() }.add(id)
        for (set in byPhone.values) { val ids = set.toList(); for (i in 1 until ids.size) link(ids[0], ids[i], Reason.SAME_PHONE) }
        val nick = HashMap<String, MutableList<Long>>()
        for (p in people) { val k = fold(p.nickname).trim(); if (k.isNotEmpty()) nick.getOrPut(k) { mutableListOf() }.add(p.id) }
        for (p in people) {
            val w = words(p.name)
            if (w.size != 1) continue
            for (other in nick[w[0]].orEmpty()) link(p.id, other, Reason.NICKNAME_NAME)
        }
        val groups = LinkedHashMap<Long, MutableList<Person>>()
        for (p in people) groups.getOrPut(find(p.id)) { mutableListOf() }.add(p)
        val out = ArrayList<Group>()
        for (members in groups.values) {
            if (members.size < 2) continue
            val ids = members.map { it.id }.toSet()
            val reasons = pairs.filterKeys { it.first in ids && it.second in ids }.values.flatten().toSet()
            out.add(Group(members.sortedWith(compareByDescending<Person> { richness(it) }.thenBy { it.id }), Reason.values().filter { it in reasons }))
        }
        return out.sortedWith(compareBy<Group>({ it.reasons.firstOrNull()?.ordinal ?: 9 }, { it.members.first().name }))
    }

    /** Every card that is in some candidate group (the rows get a «possible duplicate» mark). */
    fun duplicateIds(groups: List<Group>): Set<Long> = groups.flatMap { g -> g.members.map { it.id } }.toSet()
}
