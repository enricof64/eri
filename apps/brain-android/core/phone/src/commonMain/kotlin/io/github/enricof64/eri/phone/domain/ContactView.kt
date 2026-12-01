// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * p2.9 (SPEC §189.33): everything the address book holds for one AGGREGATED contact — the
 * data rows of all its raw contacts (Google, DAVx⁵, WhatsApp…) — as the contact page shows
 * it, like Samsung's detail. Pure: [ContactViews.from] turns raw rows into it, unit-tested.
 */
data class LabelledValue(val value: String, val typeKey: String, val customLabel: String? = null)

data class LinkedApp(
    /** com.whatsapp / com.whatsapp.w4b, or [CLONE] for the Dual Messenger copy. */
    val packageName: String,
    val messageRow: Long? = null,
    val voiceRow: Long? = null,
    val videoRow: Long? = null,
    val mimes: Map<Long, String> = emptyMap(),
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
            r.values["data3"]?.takeIf { r.values["data2"] == "0" && it.isNotBlank() })
        // the same number from Google, DAVx⁵ and WhatsApp is one number
        val phones = ArrayList<LabelledValue>()
        of(Mime.PHONE).map { lv(it) }.filter { it.value.isNotEmpty() }.forEach { p ->
            val d = p.value.filter { it.isDigit() || it == '+' }
            if (phones.none { it.value.filter { ch -> ch.isDigit() || ch == '+' } == d || PhoneNumbers.same(it.value, p.value) }) phones += p
        }
        fun distinctValues(list: List<LabelledValue>) = list.filter { it.value.isNotEmpty() }.distinctBy { it.value.lowercase() }
        val postal = of(Mime.POSTAL).map { r ->
            val formatted = r.values["data1"]?.trim().orEmpty().ifEmpty {
                listOf("data4", "data9", "data7", "data8", "data10").mapNotNull { r.values[it]?.trim()?.takeIf { v -> v.isNotEmpty() } }.joinToString(", ")
            }
            LabelledValue(formatted.replace(Regex("\\s*\\n\\s*"), ", "), typeKey(r.mime, r.values["data2"]))
        }
        val org = of(Mime.ORG).firstOrNull()
        // linked apps: only where the contact is registered (the sync adapter wrote its rows)
        val linked = rows.mapNotNull { r -> whatsAppRow(r.mime)?.let { (pkg, kind) -> Triple(pkg, kind, r) } }
            .groupBy { it.first }.map { (pkg, list) ->
                LinkedApp(pkg,
                    messageRow = list.firstOrNull { it.second == "profile" }?.third?.rowId,
                    voiceRow = list.firstOrNull { it.second == "voip.call" }?.third?.rowId,
                    videoRow = list.firstOrNull { it.second == "video.call" }?.third?.rowId,
                    mimes = list.associate { it.third.rowId to it.third.mime })
            }.sortedBy { if (it.packageName == WA) 0 else 1 }
        // the Dual Messenger copy lives in another Android user: its rows are not visible here.
        // Shown only next to a main-WhatsApp registration (most often the same number), chat only.
        val withClone = if (cloneAvailable && linked.any { it.packageName == WA }) linked + LinkedApp(LinkedApp.CLONE) else linked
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
