// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.phone.domain.PersonHeatmap
import io.github.enricof64.eri.shared.model.CallerBirthday
import io.github.enricof64.eri.shared.model.CallerCommitment
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerImportant
import io.github.enricof64.eri.shared.model.CallerLastContact
import io.github.enricof64.eri.shared.model.CallerRelation
import io.github.enricof64.eri.shared.model.CallerSummary
import kotlinx.datetime.LocalDate
import kotlinx.datetime.daysUntil
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull

/**
 * The PERSON PAGE of the apps, the pure part: the paths it calls and what it makes of the answers. The phone keeps the names and
 * numbers (its own address book, synced by CardDAV); this page is for what the phone cannot show. No Android, no clock, no network:
 * the screens draw what this returns. It mirrors the web page (`eri-brain-dashboard/js/people/model.js`, `duplicates.js`), whose
 * golden cases the tests below repeat. Every parser forgives what it does not know, so a server that adds a field never breaks a screen.
 * Fictional data in the tests.
 */
object PeoplePaths {
    private const val ROOT = "/v1/app/people"
    fun card(id: Long, today: String) = "$ROOT/$id/card?today=$today"
    fun summary(id: Long) = "$ROOT/$id/summary"
    fun regenerate(id: Long) = "$ROOT/$id/summary/regenerate"
    fun tree(id: Long) = "$ROOT/$id/tree"
    const val RELATIONS = "$ROOT/relations?scope=all"
    const val PROPOSE = "$ROOT/relations/propose"
    fun relation(id: Long) = "$ROOT/relations/$id"
    fun confirmRelation(id: Long) = "$ROOT/relations/$id/confirm"
    const val ADD_RELATION = "$ROOT/relations"
    fun interactions(id: Long, limit: Int = 100) = "$ROOT/$id/interactions?limit=$limit"
    fun interaction(id: Long) = "$ROOT/interactions/$id"
    fun heatmap(id: Long, year: Int, kinds: Set<String> = emptySet()): String {
        val k = PersonHeatmap.kindQuery(kinds)
        return "$ROOT/$id/heatmap?year=$year" + if (k.isEmpty()) "" else "&kind=$k"
    }
    fun photos(id: Long, limit: Int = 12) = "$ROOT/$id/photos?limit=$limit"
    fun commitments(id: Long) = "$ROOT/$id/commitments"
    fun commitment(id: Long) = "$ROOT/commitments/$id"
    fun self(id: Long) = "$ROOT/$id/self"
    const val MERGE = "$ROOT/merge"

    /** The contacts of the list (search and duplicates) and the number index (the same key the caller index uses). */
    fun contacts(query: String, limit: Int = 100) = "/v1/app/contacts?limit=$limit" + if (query.isBlank()) "" else "&q=${enc(query.trim())}"
    const val CALLER_INDEX = "/v1/app/caller/index"

    internal fun enc(s: String): String = buildString {
        for (b in s.encodeToByteArray()) {
            val c = b.toInt() and 0xff
            if ((c in 'a'.code..'z'.code) || (c in 'A'.code..'Z'.code) || (c in '0'.code..'9'.code) || c == '-'.code || c == '_'.code || c == '.'.code || c == '~'.code) append(c.toChar())
            else append('%').append("0123456789ABCDEF"[c shr 4]).append("0123456789ABCDEF"[c and 15])
        }
    }
}

// ── tolerant readers ─────────────────────────────────────────────────────────────

internal fun JsonElement?.obj(): JsonObject? = this as? JsonObject
internal fun JsonElement?.arr(): JsonArray = this as? JsonArray ?: JsonArray(emptyList())
internal fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.contentOrNull
internal fun JsonObject.lng(k: String): Long? = (this[k] as? JsonPrimitive)?.let { it.longOrNull ?: it.contentOrNull?.toLongOrNull() }
internal fun JsonObject.int(k: String): Int? = (this[k] as? JsonPrimitive)?.intOrNull
internal fun JsonObject.bool(k: String): Boolean = (this[k] as? JsonPrimitive)?.booleanOrNull ?: false

/** The relation codes the picker offers, in the server's order (`pim.relation_type`). */
val REL_TYPES = listOf("partner", "spouse", "parent", "child", "sibling", "grandparent", "grandchild", "uncle_aunt", "nibling", "cousin",
    "parent_in_law", "child_in_law", "sibling_in_law", "friend", "colleague", "neighbour", "acquaintance", "other")
val INVERSE = mapOf("partner" to "partner", "spouse" to "spouse", "parent" to "child", "child" to "parent", "sibling" to "sibling",
    "grandparent" to "grandchild", "grandchild" to "grandparent", "uncle_aunt" to "nibling", "nibling" to "uncle_aunt", "cousin" to "cousin",
    "parent_in_law" to "child_in_law", "child_in_law" to "parent_in_law", "sibling_in_law" to "sibling_in_law", "friend" to "friend",
    "colleague" to "colleague", "neighbour" to "neighbour", "acquaintance" to "acquaintance", "other" to "other")
private val FAMILY = setOf("partner", "spouse", "parent", "child", "sibling", "grandparent", "grandchild", "uncle_aunt", "nibling", "cousin",
    "parent_in_law", "child_in_law", "sibling_in_law")
private val SIDED = setOf("grandparent", "uncle_aunt", "cousin")

object PersonPage {
    // ── the card and the summary ─────────────────────────────────────────────────

    /** The stored text of a person's summary. [machine] = written by the model from third-party data: unverified, shown as such. */
    data class Summary(val text: String?, val pinned: Boolean, val machine: Boolean, val stale: Boolean, val generatedAt: String?)

    fun summary(e: JsonElement?): Summary {
        val o = e.obj() ?: return Summary(null, false, false, false, null)
        val text = o.str("text")?.trim()?.takeIf { it.isNotEmpty() }
        return Summary(text, o.bool("pinned"), text != null && o.str("origin") != "owner", o.bool("stale"), o.str("generated_at"))
    }

    /**
     * `GET /v1/people/{id}/card` as the [CallerContact] the call screen's card already draws ([io.github.enricof64.eri.phone.domain.PersonCards]),
     * so the page and the call screen can never disagree about what a card says (and the locked-phone withholding is one rule).
     */
    fun card(e: JsonElement?, fallbackId: Long): CallerContact {
        val o = e.obj() ?: return CallerContact(id = fallbackId.toString())
        val s = o.obj("summary")
        val last = o.obj("last")
        val imp = o.obj("important")
        val bd = imp?.obj("birthday")
        return CallerContact(
            id = (o.lng("person_id") ?: fallbackId).toString(),
            name = o.str("name").orEmpty(),
            firstName = o.str("first_name"), lastName = o.str("last_name"), nickname = o.str("nickname"),
            isSelf = o.bool("is_self"),
            summary = s?.let { CallerSummary(it.str("text"), it.bool("pinned"), it.str("generated_at"), it.bool("stale")) },
            lastContact = last?.let { CallerLastContact(it.str("date"), it.str("kind"), it.str("text"), it.bool("counts")) },
            important = imp?.let {
                CallerImportant(
                    birthday = bd?.let { b -> CallerBirthday(b.str("month_day"), b.int("in_days"), b.int("age")) },
                    relations = it["relations"].arr().mapNotNull { r -> r.obj()?.let { x -> CallerRelation(x.str("code").orEmpty(), x.str("side")) } },
                    commitments = it["commitments"].arr().mapNotNull { r -> r.obj()?.let { x -> CallerCommitment(x.str("text").orEmpty(), x.str("due"), x.str("direction")) } },
                    notes = it["notes"].arr().mapNotNull { n -> (n as? JsonPrimitive)?.contentOrNull },
                )
            },
        )
    }

    private fun JsonObject.obj(k: String): JsonObject? = this[k].obj()

    // ── relations ────────────────────────────────────────────────────────────────

    /** «[name] is [rel] of this person» (`is` in the server's answer), from the point of view of the page's person. */
    data class TreeEntry(val personId: Long, val name: String, val rel: String, val side: String?, val source: String, val scope: String)
    data class Between(val id: Long?, val personName: String, val type: String, val otherName: String, val side: String?, val proposed: Boolean)

    data class TreeView(
        val isMe: Boolean,
        val family: List<TreeEntry>,
        val others: List<TreeEntry>,
        val proposed: List<TreeEntry>,
        val around: List<Between>,
        val empty: Boolean,
    )

    private fun relOrder(): Comparator<TreeEntry> =
        compareBy<TreeEntry> { REL_TYPES.indexOf(it.rel).let { i -> if (i < 0) REL_TYPES.size else i } }.thenBy { it.name.lowercase() }

    /** The tree in the page's order: confirmed family, the rest, and the proposals alone (the person confirms each one). */
    fun tree(e: JsonElement?): TreeView {
        val o = e.obj()
        val rel = o?.get("relations").arr().mapNotNull { r ->
            val x = r.obj() ?: return@mapNotNull null
            val pid = x.lng("person_id") ?: return@mapNotNull null
            TreeEntry(pid, x.str("name").orEmpty(), x.str("is").orEmpty(), x.str("side"), x.str("source") ?: "manual", x.str("scope").orEmpty())
        }
        val around = o?.get("among_others").arr().mapNotNull { r ->
            val x = r.obj() ?: return@mapNotNull null
            Between(x.lng("id"), x.str("person_name").orEmpty(), x.str("type").orEmpty(), x.str("other_name").orEmpty(), x.str("side"), x.str("source") == "proposed")
        }
        val confirmed = rel.filter { it.source != "proposed" }
        return TreeView(
            isMe = o?.bool("is_me") == true,
            family = confirmed.filter { it.rel in FAMILY }.sortedWith(relOrder()),
            others = confirmed.filter { it.rel !in FAMILY }.sortedWith(relOrder()),
            proposed = rel.filter { it.source == "proposed" }.sortedWith(relOrder()),
            around = around.filter { !it.proposed },
            empty = rel.isEmpty() && around.isEmpty(),
        )
    }

    data class RelRow(val id: Long, val personId: Long, val otherId: Long, val type: String)

    /** `GET /relations`: the stored rows with the ids the tree does not carry. */
    fun relationRows(e: JsonElement?): List<RelRow> = e.obj()?.get("relations").arr().mapNotNull { r ->
        val x = r.obj() ?: return@mapNotNull null
        RelRow(x.lng("id") ?: return@mapNotNull null, x.lng("person_id") ?: return@mapNotNull null, x.lng("other_id") ?: return@mapNotNull null, x.str("type").orEmpty())
    }

    /** The id of the stored relation that says «a is [type] of b» (written either way round), or null. */
    fun findRelationId(rows: List<RelRow>, a: Long, type: String, b: Long): Long? {
        val inv = INVERSE[type]
        return rows.firstOrNull { (it.personId == a && it.otherId == b && it.type == type) || (it.personId == b && it.otherId == a && it.type == inv) }?.id
    }

    /** A body for a relation written from this page: «[other] is [type] of [self]». Null when it is not a valid one. */
    fun relationBody(selfId: Long, otherId: Long, type: String, side: String?): kotlinx.serialization.json.JsonObject? {
        if (type !in REL_TYPES || otherId <= 0 || otherId == selfId) return null
        return kotlinx.serialization.json.buildJsonObject {
            put("person_id", JsonPrimitive(otherId)); put("other_id", JsonPrimitive(selfId)); put("type", JsonPrimitive(type))
            if (type in SIDED && (side == "maternal" || side == "paternal")) put("side", JsonPrimitive(side))
        }
    }

    // ── interactions (the timeline) ───────────────────────────────────────────────

    data class Interaction(val id: Long, val date: String, val kind: String, val source: String, val summary: String, val description: String)
    data class Counts(val n: Int, val inbound: Int, val outbound: Int)
    data class Entry(val id: Long, val kind: String, val source: String, val date: String, val counts: Counts?, val title: String, val text: String, val editable: Boolean)
    data class Month(val month: String, val entries: List<Entry>)

    private val TEXT_SOURCES = setOf("manual", "call_note", "messaging", "mail")
    private val EDITABLE_TEXT = setOf("messaging", "mail")
    private val COUNTS = Regex("""^×(\d{1,6}) \(↓(\d{1,6}) ↑(\d{1,6})\)$""")

    fun interactions(e: JsonElement?): List<Interaction> = e.obj()?.get("interactions").arr().mapNotNull { r ->
        val x = r.obj() ?: return@mapNotNull null
        Interaction(x.lng("id") ?: return@mapNotNull null, (x.str("date") ?: x.str("occurred_at")).orEmpty().take(10),
            x.str("kind").orEmpty(), x.str("source").orEmpty(), x.str("summary").orEmpty(), x.str("description").orEmpty())
    }

    /** `×12 (↓8 ↑4)`, the counts line the ingest writes; anything else is null. */
    fun counts(summary: String): Counts? = COUNTS.matchEntire(summary.trim())?.destructured?.let { (n, i, o) -> Counts(n.toInt(), i.toInt(), o.toInt()) }

    private fun clip(v: String, n: Int): String {
        val t = v.replace(Regex("\\s+"), " ").trim()
        return if (t.length > n) t.take(n - 1) + "…" else t
    }

    /** What one row shows: counts for a day of messages or mails, a title otherwise, and the short text (a transcript or an import shows none). */
    fun entry(r: Interaction): Entry {
        val c = counts(r.summary)
        return Entry(r.id, r.kind, r.source, r.date, c, if (c != null) "" else clip(r.summary, 500),
            if (r.source in TEXT_SOURCES) clip(r.description, 320) else "", r.source in EDITABLE_TEXT)
    }

    /** Newest first, grouped by month, narrowed by [kind] (empty = every kind). */
    fun timeline(items: List<Interaction>, kind: String = ""): List<Month> {
        val rows = items.filter { kind.isEmpty() || it.kind == kind }.sortedWith(compareByDescending<Interaction> { it.date }.thenByDescending { it.id })
        val out = ArrayList<Month>()
        var cur: String? = null
        var bucket = ArrayList<Entry>()
        for (r in rows) {
            val m = r.date.take(7)
            if (cur != m) { if (cur != null) out.add(Month(cur, bucket)); cur = m; bucket = ArrayList() }
            bucket.add(entry(r))
        }
        if (cur != null) out.add(Month(cur, bucket))
        return out
    }

    // ── commitments ───────────────────────────────────────────────────────────────

    data class Commitment(val id: Long, val text: String, val direction: String, val due: String?, val status: String, val source: String, val dueState: DueState = DueState.NONE)
    enum class DueState { NONE, OVERDUE, SOON, LATER }
    data class Commitments(val proposed: List<Commitment>, val mine: List<Commitment>, val theirs: List<Commitment>, val closed: List<Commitment>) {
        val isEmpty: Boolean get() = proposed.isEmpty() && mine.isEmpty() && theirs.isEmpty() && closed.isEmpty()
    }

    fun commitmentRows(e: JsonElement?): List<Commitment> = e.obj()?.get("commitments").arr().mapNotNull { r ->
        val x = r.obj() ?: return@mapNotNull null
        Commitment(x.lng("id") ?: return@mapNotNull null, x.str("text").orEmpty(), x.str("direction").orEmpty(), x.str("due")?.take(10),
            x.str("status").orEmpty(), x.str("source").orEmpty())
    }

    private fun parse(d: String?): LocalDate? = d?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() }

    /** By what the person has to do about each: to confirm, mine, theirs, closed. [today] is an ISO date. */
    fun commitments(list: List<Commitment>, today: String): Commitments {
        val t = parse(today)
        fun withState(c: Commitment): Commitment {
            val d = parse(c.due)
            if (d == null || t == null || c.status != "open") return c.copy(dueState = DueState.NONE)
            return c.copy(dueState = when {
                d < t -> DueState.OVERDUE
                t.daysUntil(d) <= 2 -> DueState.SOON
                else -> DueState.LATER
            })
        }
        val byDue = compareBy<Commitment>({ it.due ?: "9999" }, { it.id })
        val open = list.filter { it.status == "open" }.map(::withState).sortedWith(byDue)
        return Commitments(
            proposed = list.filter { it.status == "proposed" }.map(::withState),
            mine = open.filter { it.direction == "owed_by_me" },
            theirs = open.filter { it.direction == "owed_to_me" },
            closed = list.filter { it.status == "done" || it.status == "dismissed" }.map(::withState).take(10),
        )
    }

    /** A body for a commitment the person writes: an empty text is none. */
    fun commitmentBody(text: String, direction: String, due: String?): JsonObject? {
        val t = text.trim()
        if (t.isEmpty()) return null
        return kotlinx.serialization.json.buildJsonObject {
            put("text", JsonPrimitive(t))
            put("direction", JsonPrimitive(if (direction == "owed_to_me") "owed_to_me" else "owed_by_me"))
            put("status", JsonPrimitive("open"))
            if (parse(due) != null) put("due", JsonPrimitive(due!!.take(10)))
        }
    }

    // ── heatmap and photos ────────────────────────────────────────────────────────

    data class HeatSummary(val longestStreak: Int, val daysWithContact: Int, val total: Int)
    data class Heat(val year: Int, val days: List<PersonHeatmap.Day>, val summary: HeatSummary?)

    fun heat(e: JsonElement?, year: Int): Heat {
        val o = e.obj()
        val days = o?.get("days").arr().mapNotNull { r ->
            val x = r.obj() ?: return@mapNotNull null
            val counts = x["counts"].obj()?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.intOrNull?.let { k to it } }?.toMap().orEmpty()
            val day = x.str("day")?.takeIf { parse(it) != null } ?: return@mapNotNull null
            PersonHeatmap.Day(day, counts, x.int("level") ?: 0)
        }
        val s = o?.get("summary").obj()?.let { HeatSummary(it.int("longest_streak") ?: 0, it.int("days_with_contact") ?: 0, it.int("total") ?: 0) }
        return Heat(o?.int("year") ?: year, days, s)
    }

    data class Photos(val linked: Boolean, val more: Boolean, val days: List<String>)

    /** The photos with this person: references only (asset ids and dates), so the page counts and dates them. */
    fun photos(e: JsonElement?): Photos {
        val o = e.obj()
        val days = o?.get("assets").arr().mapNotNull { r -> r.obj()?.str("taken_at")?.take(10) }.distinct()
        return Photos(o?.bool("linked") == true, o?.bool("more") == true, days)
    }

    // ── merge ─────────────────────────────────────────────────────────────────────

    /** What a merge would move and drop, in counts (`dry_run: true`), or what it did (`merged: true`). */
    data class MergeReport(val dryRun: Boolean, val merged: Boolean, val winner: Long, val loser: Long, val moved: Map<String, Int>, val dropped: Map<String, Int>)

    fun mergeReport(e: JsonElement?): MergeReport? {
        val o = e.obj() ?: return null
        fun counts(k: String) = o[k].obj()?.mapNotNull { (n, v) -> (v as? JsonPrimitive)?.intOrNull?.let { n to it } }?.toMap().orEmpty()
        return MergeReport(o.bool("dry_run"), o.bool("merged"), o.lng("winner_id") ?: return null, o.lng("loser_id") ?: return null, counts("moved"), counts("dropped"))
    }

    fun mergeBody(winner: Long, loser: Long, confirm: Boolean): JsonObject = kotlinx.serialization.json.buildJsonObject {
        put("winner_id", JsonPrimitive(winner)); put("loser_id", JsonPrimitive(loser)); put("confirm", JsonPrimitive(confirm))
    }
}
