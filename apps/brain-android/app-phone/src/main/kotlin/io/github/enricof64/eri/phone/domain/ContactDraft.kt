package io.github.enricof64.eri.phone.domain

/**
 * The in-app contact editor (SPEC §189.18, full field set §189.24): a contact as the
 * ContactsContract.Data rows of its raw contact, so whatever account holds it (DAVx⁵ →
 * Nextcloud → Monica, Google, local) syncs every field. Only the mimetypes the editor knows
 * are loaded; rows of any other mimetype are never touched, so editing round-trips them.
 * Values are keyed by ContactsContract's generic column names (`data1` … `data14`).
 */
data class DataRow(val mime: String, val values: Map<String, String> = emptyMap(), val rowId: Long? = null) {
    operator fun get(col: String): String = values[col].orEmpty()
    fun with(col: String, v: String) = copy(values = values + (col to v))
}

/** The mimetypes the editor shows and their content columns (empty in all = an empty row). */
object Mime {
    const val NAME = "vnd.android.cursor.item/name"
    const val NICKNAME = "vnd.android.cursor.item/nickname"
    const val PHONE = "vnd.android.cursor.item/phone_v2"
    const val EMAIL = "vnd.android.cursor.item/email_v2"
    const val ORG = "vnd.android.cursor.item/organization"
    const val POSTAL = "vnd.android.cursor.item/postal-address_v2"
    const val EVENT = "vnd.android.cursor.item/contact_event"
    const val WEBSITE = "vnd.android.cursor.item/website"
    const val RELATION = "vnd.android.cursor.item/relation"
    const val NOTE = "vnd.android.cursor.item/note"
    const val GROUP = "vnd.android.cursor.item/group_membership"

    /** StructuredName: prefix d4, given d2, middle d5, family d3, suffix d6, phonetic given d7 / middle d8 / family d9. */
    val CONTENT: Map<String, List<String>> = mapOf(
        NAME to listOf("data4", "data2", "data5", "data3", "data6", "data7", "data8", "data9"),
        NICKNAME to listOf("data1"),
        PHONE to listOf("data1"),
        EMAIL to listOf("data1"),
        ORG to listOf("data1", "data5", "data4"),       // company, department, job title
        POSTAL to listOf("data4", "data7", "data8", "data9", "data10"), // street, city, region, postcode, country
        EVENT to listOf("data1"),                         // date, yyyy-MM-dd or --MM-dd
        WEBSITE to listOf("data1"),
        RELATION to listOf("data1"),
        NOTE to listOf("data1"),
        GROUP to listOf("data1"),                         // group row id
    )
    val ALL: Set<String> get() = CONTENT.keys

    fun empty(r: DataRow): Boolean = CONTENT[r.mime].orEmpty().all { r[it].isBlank() }
}

/** `TYPE` (data2) values of ContactsContract per kind, with the editor's label keys. */
object Types {
    val PHONE = linkedMapOf(2 to "mobile", 1 to "home", 3 to "work", 4 to "fax_work", 7 to "other")
    val EMAIL = linkedMapOf(1 to "home", 2 to "work", 3 to "other")
    val POSTAL = linkedMapOf(1 to "home", 2 to "work", 3 to "other")
    val EVENT = linkedMapOf(3 to "birthday", 1 to "anniversary", 2 to "other")
    /** Relation types (Monica's relationships map onto these). */
    val RELATION = linkedMapOf(14 to "spouse", 13 to "partner", 3 to "child", 9 to "mother", 6 to "father", 10 to "parent",
        2 to "brother", 12 to "sister", 7 to "friend", 0 to "custom")
}

/** A contacts account the editor can write to. [type] null = the phone's own (local) contacts. */
data class ContactAccount(val type: String?, val name: String?)

data class ContactDraft(
    val rows: List<DataRow> = listOf(DataRow(Mime.NAME), DataRow(Mime.PHONE, mapOf("data2" to "2"))),
    /** The raw contact being edited; null = a new contact. */
    val rawId: Long? = null,
    val contactId: Long? = null,
    val account: ContactAccount? = null,
    /** New photo (JPEG) to write; null = unchanged. [removePhoto] = delete the current one. */
    val photo: ByteArray? = null,
    val removePhoto: Boolean = false,
    val hasPhoto: Boolean = false,
    /** The current photo (thumbnail bytes), for the editor's preview only. */
    val photoPreview: ByteArray? = null,
    /** `content://…` of the contact's ringtone; null = the phone's default. */
    val ringtone: String? = null,
) {
    fun of(mime: String): List<DataRow> = rows.filter { it.mime == mime }
    val name: DataRow get() = of(Mime.NAME).firstOrNull() ?: DataRow(Mime.NAME)
    val displayName: String get() = listOf(name["data4"], name["data2"], name["data5"], name["data3"], name["data6"])
        .map { it.trim() }.filter { it.isNotEmpty() }.joinToString(" ")
    /** Something to save: a name, a number, an e-mail or a company. */
    val valid: Boolean get() = displayName.isNotEmpty() || of(Mime.PHONE).any { it["data1"].any(Char::isDigit) } ||
        of(Mime.EMAIL).any { it["data1"].contains('@') } || of(Mime.ORG).any { it["data1"].isNotBlank() }

    /** Replaces the [i]-th row of [mime] (adds it when there is none yet). */
    fun set(mime: String, i: Int, row: DataRow): ContactDraft {
        var k = -1
        var done = false
        val out = rows.map { r -> if (r.mime == mime && ++k == i) { done = true; row } else r }
        return copy(rows = if (done) out else out + row)
    }

    fun add(row: DataRow) = copy(rows = rows + row)

    fun remove(mime: String, i: Int): ContactDraft {
        var k = -1
        return copy(rows = rows.filterNot { it.mime == mime && ++k == i })
    }

    override fun equals(other: Any?): Boolean = other is ContactDraft && rows == other.rows && rawId == other.rawId &&
        account == other.account && (photo?.contentEquals(other.photo ?: ByteArray(0)) ?: (other.photo == null)) &&
        removePhoto == other.removePhoto && ringtone == other.ringtone

    override fun hashCode(): Int = rows.hashCode()
}

sealed interface Change {
    data class Insert(val mime: String, val values: Map<String, String>) : Change
    data class Update(val rowId: Long, val values: Map<String, String>) : Change
    data class Delete(val rowId: Long) : Change
}

object ContactDiff {
    private fun clean(m: Map<String, String>) = m.mapValues { it.value.trim() }

    /**
     * The row changes from [before] (the loaded contact; empty for a new one) to [after]: a
     * row with an id that disappeared or was emptied → delete; changed values → update with
     * only the columns the editor knows (the others stay as they are); a new non-empty row →
     * insert. Rows of mimetypes the editor does not know are in neither list: never touched.
     */
    fun plan(before: ContactDraft, after: ContactDraft): List<Change> {
        val out = ArrayList<Change>()
        val old = before.rows.filter { it.rowId != null }.associateBy { it.rowId!! }
        val kept = after.rows.mapNotNull { it.rowId }.toSet()
        old.keys.filter { it !in kept }.forEach { out += Change.Delete(it) }
        for (r in after.rows) {
            val v = clean(r.values)
            val id = r.rowId
            when {
                id == null -> if (!Mime.empty(r)) out += Change.Insert(r.mime, v.filterValues { it.isNotEmpty() })
                Mime.empty(r) -> out += Change.Delete(id)
                old[id] != null && clean(old.getValue(id).values) != v -> out += Change.Update(id, v)
            }
        }
        return out
    }
}

/**
 * Which accounts the editor offers (SPEC §189.18): the accounts that already hold contacts,
 * kept only if their sync adapter UPLOADS contacts (Google, DAVx⁵/Nextcloud…) or they are
 * the phone's own; read-only ones (WhatsApp, Telegram, Signal…) are left out. Local first.
 */
object ContactAccounts {
    private val LOCAL_TYPES = setOf("vnd.sec.contact.phone", "com.android.localphone", "local")
    private val DAVX = setOf("at.bitfire.davdroid.address_book", "bitfire.at.davdroid", "at.bitfire.davdroid")

    fun writable(found: List<ContactAccount>, uploadTypes: Set<String>): List<ContactAccount> {
        val local = found.firstOrNull { it.type in LOCAL_TYPES } ?: ContactAccount(null, null)
        val others = found.filter { it.type != null && it.type !in LOCAL_TYPES && it.type in uploadTypes }.distinct()
        return listOf(local) + others.sortedBy { it.name.orEmpty().lowercase() }
    }

    /**
     * The account a new contact goes to (§189.24): the last one used, else the first DAVx⁵
     * address book (Nextcloud → Monica), else the first synced one, else local.
     */
    fun default(accounts: List<ContactAccount>, last: ContactAccount?): ContactAccount? =
        last?.takeIf { it in accounts } ?: accounts.firstOrNull { it.type in DAVX }
            ?: accounts.firstOrNull { it.type != null && it.type !in LOCAL_TYPES } ?: accounts.firstOrNull()

    /** As Samsung shows it: the account's own name (a DAVx⁵ address book is «Contacts (<account>)»). */
    fun label(a: ContactAccount): String = when (a.type) {
        null, in LOCAL_TYPES -> "local"
        "com.google" -> "Google · ${a.name.orEmpty()}"
        in DAVX -> a.name ?: "DAVx⁵"
        else -> a.name ?: a.type
    }
}
