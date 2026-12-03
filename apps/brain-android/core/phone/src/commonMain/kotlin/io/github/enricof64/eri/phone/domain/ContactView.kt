// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * p2.9 (SPEC §189.33): everything the address book holds for one AGGREGATED contact — the
 * data rows of all its raw contacts (Google, DAVx⁵, WhatsApp…) — as the contact page shows
 * it, like Samsung's detail. Pure: [ContactViews.from] turns raw rows into it, unit-tested.
 */
data class LabelledValue(
    val value: String, val typeKey: String, val customLabel: String? = null,
    /** ContactsContract `TYPE` (data2) as stored, for phones: decides which row actions make sense ([PhoneKinds]). */
    val typeCode: Int? = null,
)

data class LinkedApp(
    /** com.whatsapp / com.whatsapp.w4b, or [CLONE] for the Dual Messenger copy. */
    val packageName: String,
    val messageRow: Long? = null,
    val voiceRow: Long? = null,
    val videoRow: Long? = null,
    val mimes: Map<Long, String> = emptyMap(),
    /** The phone number this registration belongs to (as the contact's own phone row shows it, else «+digits»). */
    val number: String? = null,
) {
    companion object { const val CLONE = "whatsapp_clone" }
}

data class ContactView(
    val contactId: Long,
    val lookupKey: String?,
    val name: String,
    val nickname: String? = null,
    val phones: List<LabelledValue> = emptyList(),
    val emails: List<LabelledValue> = emptyList(),
    val addresses: List<LabelledValue> = emptyList(),
    val events: List<LabelledValue> = emptyList(),
    val company: String? = null,
    val department: String? = null,
    val jobTitle: String? = null,
    val websites: List<String> = emptyList(),
    val relations: List<LabelledValue> = emptyList(),
    val groups: List<String> = emptyList(),
    val notes: List<String> = emptyList(),
    /** Accounts of origin, readable («Google · a@example.org», «DAVx⁵», «WhatsApp»). */
    val accounts: List<String> = emptyList(),
    val linked: List<LinkedApp> = emptyList(),
    val starred: Boolean = false,
    val photoUri: String? = null,
)

/** One row of ContactsContract.Data, with the account of its raw contact. */
data class RawRow(val rowId: Long, val mime: String, val values: Map<String, String>, val accountType: String?)

/**
 * p2.10 (DESIGN.md §3): «Gruppi» is no longer a card of its own — this is the only remaining
 * trace, a badge next to the name for the «In Case of Emergency» group, by its real title
 * (an Android contact group this phone's address book actually has), never invented.
 */
val ContactView.isIce: Boolean get() = groups.any { it.equals("ICE", ignoreCase = true) }

object ContactViews {
    private const val WA = "com.whatsapp"
    private const val WA_B = "com.whatsapp.w4b"

    private fun typeKey(mime: String, type: String?): String {
        val t = type?.toIntOrNull()
        return when (mime) {
            Mime.PHONE -> Types.PHONE[t]
            Mime.EMAIL -> Types.EMAIL[t]
            Mime.POSTAL -> Types.POSTAL[t]
            Mime.EVENT -> Types.EVENT[t]
            Mime.RELATION -> Types.RELATION[t]
            else -> null
        } ?: if (t == 0) "custom" else "other"
    }

    /**
     * The number a WhatsApp data row stands for: its `data1` is the JID («<digits>@s.whatsapp.net» — privacy-guard: allow, a format, not an id), else the digits
     * of its `data3` label. Shown as the contact's own phone row when one matches (same formatting the card already
     * shows), otherwise as «+digits». Null when the row carries no number at all.
     */
    fun whatsAppNumber(r: RawRow, phones: List<LabelledValue>): String? {
        val jid = r.values["data1"].orEmpty().substringBefore('@').filter { it.isDigit() }
        val digits = jid.ifEmpty { r.values["data3"].orEmpty().filter { it.isDigit() } }
        if (digits.length < 5) return null
        return phones.firstOrNull { PhoneNumbers.same(it.value, "+$digits") }?.value ?: "+$digits"
    }

    /** The WhatsApp variant of a data row's mimetype, and what the row does. */
    fun whatsAppRow(mime: String): Pair<String, String>? {
        val m = Regex("^vnd\\.android\\.cursor\\.item/vnd\\.com\\.whatsapp(\\.w4b)?\\.(profile|voip\\.call|video\\.call)$").find(mime) ?: return null
        val pkg = if (m.groupValues[1].isNotEmpty()) WA_B else WA
        return pkg to m.groupValues[2]
    }

    fun from(
        contactId: Long, lookupKey: String?, displayName: String, rows: List<RawRow>,
        accounts: List<Pair<String?, String?>>, groupTitles: Map<String, String> = emptyMap(),
        starred: Boolean = false, photoUri: String? = null, cloneAvailable: Boolean = false,
    ): ContactView {
        fun of(mime: String) = rows.filter { it.mime == mime }
        fun lv(r: RawRow, col: String = "data1") = LabelledValue(r.values[col].orEmpty().trim(), typeKey(r.mime, r.values["data2"]),
            r.values["data3"]?.takeIf { r.values["data2"] == "0" && it.isNotBlank() }, r.values["data2"]?.toIntOrNull())
        // the same number from Google, DAVx⁵ and WhatsApp is one number
        val phones = ArrayList<LabelledValue>()
        of(Mime.PHONE).map { lv(it) }.filter { it.value.isNotEmpty() }.forEach { p ->
            val d = p.value.filter { it.isDigit() || it == '+' }
            val i = phones.indexOfFirst { it.value.filter { ch -> ch.isDigit() || ch == '+' } == d || PhoneNumbers.same(it.value, p.value) }
            if (i < 0) phones += p
            else if (!PhoneKinds.isMobile(phones[i].typeCode) && PhoneKinds.isMobile(p.typeCode)) phones[i] = p // the mobile entry wins
        }
        fun distinctValues(list: List<LabelledValue>) = list.filter { it.value.isNotEmpty() }.distinctBy { it.value.lowercase() }
        val postal = of(Mime.POSTAL).map { r ->
            val formatted = r.values["data1"]?.trim().orEmpty().ifEmpty {
                listOf("data4", "data9", "data7", "data8", "data10").mapNotNull { r.values[it]?.trim()?.takeIf { v -> v.isNotEmpty() } }.joinToString(", ")
            }
            LabelledValue(formatted.replace(Regex("\\s*\\n\\s*"), ", "), typeKey(r.mime, r.values["data2"]))
        }
        val org = of(Mime.ORG).firstOrNull()
        // linked apps: only where the contact is registered (the sync adapter wrote its rows), ONE per
        // (app, number): a person with two mobiles has a WhatsApp registration for each of them.
        val linked = rows.mapNotNull { r -> whatsAppRow(r.mime)?.let { (pkg, kind) -> Triple(pkg, kind, r) } }
            .groupBy { it.first to whatsAppNumber(it.third, phones) }.map { (key, list) ->
                LinkedApp(key.first,
                    messageRow = list.firstOrNull { it.second == "profile" }?.third?.rowId,
                    voiceRow = list.firstOrNull { it.second == "voip.call" }?.third?.rowId,
                    videoRow = list.firstOrNull { it.second == "video.call" }?.third?.rowId,
                    mimes = list.associate { it.third.rowId to it.third.mime }, number = key.second)
            }.sortedBy { if (it.packageName == WA) 0 else 1 }
        // the Dual Messenger copy lives in another Android user: its rows are not visible here.
        // Shown next to each main-WhatsApp registration (most often the same number), chat only.
        val withClone = if (cloneAvailable) linked + linked.filter { it.packageName == WA }.map { LinkedApp(LinkedApp.CLONE, number = it.number) } else linked
        return ContactView(
            contactId = contactId, lookupKey = lookupKey, name = displayName,
            nickname = of(Mime.NICKNAME).firstOrNull()?.values?.get("data1")?.trim()?.takeIf { it.isNotEmpty() },
            phones = phones, emails = distinctValues(of(Mime.EMAIL).map { lv(it) }), addresses = distinctValues(postal),
            events = distinctValues(of(Mime.EVENT).map { lv(it) }),
            company = org?.values?.get("data1")?.trim()?.takeIf { it.isNotEmpty() },
            department = org?.values?.get("data5")?.trim()?.takeIf { it.isNotEmpty() },
            jobTitle = org?.values?.get("data4")?.trim()?.takeIf { it.isNotEmpty() },
            websites = of(Mime.WEBSITE).mapNotNull { it.values["data1"]?.trim()?.takeIf { v -> v.isNotEmpty() } }.distinct(),
            relations = distinctValues(of(Mime.RELATION).map { lv(it) }),
            groups = of(Mime.GROUP).mapNotNull { groupTitles[it.values["data1"]] }.filter { it.isNotBlank() }.distinct(),
            notes = of(Mime.NOTE).mapNotNull { it.values["data1"]?.trim()?.takeIf { v -> v.isNotEmpty() } }.distinct(),
            accounts = accounts.map { (t, n) -> accountLabel(t, n) }.distinct(),
            linked = withClone, starred = starred, photoUri = photoUri,
        )
    }

    fun accountLabel(type: String?, name: String?): String = when {
        type == null -> "Telefono"
        type == "com.google" -> "Google" + (name?.let { " · $it" } ?: "")
        type.startsWith("at.bitfire.davdroid") -> "DAVx⁵" + (name?.let { " · $it" } ?: "")
        type == WA -> "WhatsApp"
        type == WA_B -> "WhatsApp Business"
        type.contains("sim", ignoreCase = true) -> "SIM"
        type.contains("samsung", ignoreCase = true) || type.contains("vnd.sec", ignoreCase = true) -> "Samsung"
        else -> name ?: type
    }
}

/** Which row actions a phone number gets, by its ContactsContract `TYPE` (null = unknown: treated as a mobile-capable number). */
object PhoneKinds {
    private const val MOBILE = 2
    private const val WORK_MOBILE = 17
    private val FAX = setOf(4, 5, 13)
    /** Types whose number can receive an SMS: mobiles, «other», custom, MMS and unknown. Landlines, work, main, fax, pager do not. */
    private val SMS = setOf(0, MOBILE, 7, WORK_MOBILE, 20)

    fun isMobile(typeCode: Int?) = typeCode == MOBILE || typeCode == WORK_MOBILE
    fun isFax(typeCode: Int?) = typeCode in FAX
    fun canCall(typeCode: Int?) = true
    fun canSms(typeCode: Int?) = typeCode == null || typeCode in SMS
    fun canVideo(typeCode: Int?) = !isFax(typeCode)
}

/** One phone number with what the address book says about it, input of [NumberOrder]. */
data class NumberEntry(val number: String, val typeCode: Int? = null, val superPrimary: Boolean = false)

/**
 * The order of a contact's numbers, whose FIRST is the one every «call this contact» path uses (favourites, the Chiama
 * tile, the keypad's hits). Without it the first was simply the first row the provider returned, often a landline.
 * Rank: the number the person chose in ERI ([chosen]), then the one flagged default in the address book, then mobiles,
 * then the rest; stable inside a rank. The same number listed twice (another account, another type) is one entry
 * that keeps the best of both.
 */
object NumberOrder {
    fun order(entries: List<NumberEntry>, chosen: String? = null): List<String> {
        val merged = ArrayList<NumberEntry>()
        for (e in entries) {
            if (e.number.isBlank()) continue
            val i = merged.indexOfFirst { it.number == e.number || PhoneNumbers.same(it.number, e.number) }
            if (i < 0) merged += e else {
                val o = merged[i]
                merged[i] = o.copy(superPrimary = o.superPrimary || e.superPrimary,
                    typeCode = if (PhoneKinds.isMobile(o.typeCode)) o.typeCode else if (PhoneKinds.isMobile(e.typeCode)) e.typeCode else o.typeCode)
            }
        }
        fun rank(e: NumberEntry) = when {
            chosen != null && (e.number == chosen || PhoneNumbers.same(e.number, chosen)) -> 0
            e.superPrimary -> 1
            PhoneKinds.isMobile(e.typeCode) -> 2
            else -> 3
        }
        return merged.sortedBy { rank(it) }.map { it.number }
    }
}
