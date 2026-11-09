package io.github.enricof64.eri.phone.domain

/**
 * The in-app contact editor (SPEC §189.18): what the person edits, and the changes that
 * turn the original into it — pure, so the ContactsContract writer only maps them to
 * ContentProviderOperations. Rows keep their ContactsContract.Data `_ID`; a new row has none.
 */
enum class PhoneLabel(val type: Int) {
    // ContactsContract.CommonDataKinds.Phone.TYPE_* values
    MOBILE(2), HOME(1), WORK(3), OTHER(7);

    companion object { fun of(type: Int) = entries.firstOrNull { it.type == type } ?: OTHER }
}

data class PhoneField(val number: String, val label: PhoneLabel = PhoneLabel.MOBILE, val rowId: Long? = null)
data class EmailField(val address: String, val rowId: Long? = null)

/** A contacts account the editor can write to. [type] null = the phone's own (local) contacts. */
data class ContactAccount(val type: String?, val name: String?)

data class ContactDraft(
    val given: String = "",
    val family: String = "",
    val phones: List<PhoneField> = listOf(PhoneField("")),
    val emails: List<EmailField> = emptyList(),
    val company: String = "",
    val notes: String = "",
    val nameRowId: Long? = null,
    val companyRowId: Long? = null,
    val notesRowId: Long? = null,
    /** The raw contact being edited; null = a new contact. */
    val rawId: Long? = null,
    val account: ContactAccount? = null,
) {
    val displayName: String get() = listOf(given.trim(), family.trim()).filter { it.isNotEmpty() }.joinToString(" ")
    /** Something to save: a name, or at least one number. */
    val valid: Boolean get() = displayName.isNotEmpty() || phones.any { it.number.any(Char::isDigit) }
}

enum class Kind { NAME, PHONE, EMAIL, COMPANY, NOTE }

sealed interface Change {
    data class Insert(val kind: Kind, val values: Map<String, String>) : Change
    data class Update(val rowId: Long, val kind: Kind, val values: Map<String, String>) : Change
    data class Delete(val rowId: Long) : Change
}

object ContactDiff {
    private fun clean(s: String) = s.trim()

    /** The changes from [before] (the loaded contact; empty draft for a new one) to [after]. */
    fun plan(before: ContactDraft, after: ContactDraft): List<Change> {
        val out = ArrayList<Change>()
        fun single(kind: Kind, rowId: Long?, old: Map<String, String>, new: Map<String, String>) {
            val empty = new.values.all { it.isBlank() }
            when {
                rowId == null && !empty -> out += Change.Insert(kind, new)
                rowId != null && empty -> out += Change.Delete(rowId)
                rowId != null && old != new -> out += Change.Update(rowId, kind, new)
            }
        }
        single(Kind.NAME, before.nameRowId,
            mapOf("given" to clean(before.given), "family" to clean(before.family)),
            mapOf("given" to clean(after.given), "family" to clean(after.family)))
        single(Kind.COMPANY, before.companyRowId, mapOf("company" to clean(before.company)), mapOf("company" to clean(after.company)))
        single(Kind.NOTE, before.notesRowId, mapOf("note" to clean(before.notes)), mapOf("note" to clean(after.notes)))

        val oldPhones = before.phones.filter { it.rowId != null }.associateBy { it.rowId!! }
        val keptPhones = after.phones.mapNotNull { it.rowId }.toSet()
        oldPhones.keys.filter { it !in keptPhones }.forEach { out += Change.Delete(it) }
        for (p in after.phones) {
            val n = clean(p.number)
            val v = mapOf("number" to n, "type" to p.label.type.toString())
            val old = p.rowId?.let { oldPhones[it] }
            when {
                p.rowId == null -> if (n.isNotEmpty()) out += Change.Insert(Kind.PHONE, v)
                n.isEmpty() -> out += Change.Delete(p.rowId)
                old != null && (clean(old.number) != n || old.label != p.label) -> out += Change.Update(p.rowId, Kind.PHONE, v)
            }
        }
        val oldEmails = before.emails.filter { it.rowId != null }.associateBy { it.rowId!! }
        val keptEmails = after.emails.mapNotNull { it.rowId }.toSet()
        oldEmails.keys.filter { it !in keptEmails }.forEach { out += Change.Delete(it) }
        for (e in after.emails) {
            val a = clean(e.address)
            val old = e.rowId?.let { oldEmails[it] }
            when {
                e.rowId == null -> if (a.isNotEmpty()) out += Change.Insert(Kind.EMAIL, mapOf("address" to a))
                a.isEmpty() -> out += Change.Delete(e.rowId)
                old != null && clean(old.address) != a -> out += Change.Update(e.rowId, Kind.EMAIL, mapOf("address" to a))
            }
        }
        return out
    }
}

/**
 * Which accounts the editor offers (SPEC §189.18): the accounts that already hold contacts,
 * kept only if their sync adapter UPLOADS contacts (Google, DAVx5/Nextcloud…) or they are
 * the phone's own; read-only ones (WhatsApp, Telegram, Signal… publish contacts, never take
 * them) are left out. The phone's local account comes first.
 */
object ContactAccounts {
    private val LOCAL_TYPES = setOf("vnd.sec.contact.phone", "com.android.localphone", "local")

    fun writable(found: List<ContactAccount>, uploadTypes: Set<String>): List<ContactAccount> {
        val local = found.firstOrNull { it.type in LOCAL_TYPES } ?: ContactAccount(null, null)
        val others = found.filter { it.type != null && it.type !in LOCAL_TYPES && it.type in uploadTypes }.distinct()
        return listOf(local) + others.sortedBy { it.name.orEmpty().lowercase() }
    }

    fun label(a: ContactAccount): String = when (a.type) {
        null, in LOCAL_TYPES -> "local"
        "com.google" -> "Google · ${a.name.orEmpty()}"
        "at.bitfire.davdroid.address_book", "bitfire.at.davdroid", "at.bitfire.davdroid" -> "DAVx⁵ · ${a.name.orEmpty()}"
        else -> a.name ?: a.type
    }
}
