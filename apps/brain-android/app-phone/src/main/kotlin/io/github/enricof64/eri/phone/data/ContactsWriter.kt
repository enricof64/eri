// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentProviderOperation
import android.content.ContentResolver
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Photo
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import androidx.core.content.edit
import io.github.enricof64.eri.phone.domain.Change
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccountPolicy
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDiff
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.DataRow
import io.github.enricof64.eri.phone.domain.Mime

/**
 * Writes the system address book (ContactsContract) for the in-app editor (SPEC §189.18,
 * §189.24): every standard data row (name parts, nickname, phones, e-mails, work, postal
 * addresses, dates, websites, relations, notes, groups, photo), so DAVx⁵ syncs it to
 * Nextcloud and Monica. Rows of other mimetypes are never touched. WRITE_CONTACTS is asked
 * the first time the editor saves.
 */
private data class Raw(val id: Long, val type: String?, val name: String?)

class ContactsWriter(context: Context) {
    private val app = context.applicationContext
    private val resolver: ContentResolver = app.contentResolver
    private val prefs = app.getSharedPreferences("phone_contacts_editor", Context.MODE_PRIVATE)
    private val cols = (1..14).map { "data$it" }

    fun canWrite() = app.checkSelfPermission(Manifest.permission.WRITE_CONTACTS) == PackageManager.PERMISSION_GRANTED

    private var counts: Map<ContactAccount, Int> = emptyMap()

    /** Every writable account (the Settings list to pick from). */
    fun allAccounts(): List<ContactAccount> {
        val c = collectAccounts(resolver, syncAdapters = {
            ContentResolver.getSyncAdapterTypes().filter { it.authority == ContactsContract.AUTHORITY && it.supportsUploading() }.map { it.accountType }
        })
        counts = c.counts
        return c.accounts
    }

    /** The accounts shown in «Save in»: the person's choice from Settings, else the DAVx⁵ address books (or all writable ones without DAVx⁵). */
    fun accounts(): List<ContactAccount> = ContactAccountPolicy.chooser(allAccounts(), shownKeys())

    /** The keys (`type|name`) picked in Settings; null = the default. */
    fun shownKeys(): Set<String>? = prefs.getStringSet("shown_accounts", null)

    fun setShownKeys(keys: Set<String>?) = prefs.edit { if (keys == null) remove("shown_accounts") else putStringSet("shown_accounts", keys) }

    /** The account a new contact starts in: the last used, else an ERI-named DAVx⁵ book, else the biggest one (§189.24). */
    fun defaultAccount(accounts: List<ContactAccount>): ContactAccount? {
        val last = prefs.getString("last_type", null)?.let { ContactAccount(it.ifEmpty { null }, prefs.getString("last_name", null)) }
        return ContactAccountPolicy.preferred(accounts, counts, last)
    }

    private fun remember(a: ContactAccount?) = prefs.edit { putString("last_type", a?.type.orEmpty()); putString("last_name", a?.name) }

    /** The groups («etichette») of [account], (row id, title). */
    fun groups(account: ContactAccount?): List<Pair<Long, String>> = runCatching {
        val out = ArrayList<Pair<Long, String>>()
        val (sel, args) = if (account?.type == null) "${ContactsContract.Groups.ACCOUNT_TYPE} IS NULL AND ${ContactsContract.Groups.DELETED} = 0" to null
        else "${ContactsContract.Groups.ACCOUNT_TYPE} = ? AND ${ContactsContract.Groups.ACCOUNT_NAME} = ? AND ${ContactsContract.Groups.DELETED} = 0" to
            arrayOf(account.type, account.name.orEmpty())
        resolver.query(ContactsContract.Groups.CONTENT_URI, arrayOf(ContactsContract.Groups._ID, ContactsContract.Groups.TITLE), sel, args, null)?.use { c ->
            while (c.moveToNext()) c.getString(1)?.takeIf { it.isNotBlank() }?.let { out += c.getLong(0) to it }
        }
        out
    }.getOrDefault(emptyList())

    /** Outcome of [loadResult]: the three reasons an edit can not start are told apart. */
    sealed interface Loaded {
        data class Ok(val draft: ContactDraft) : Loaded
        /** Only app accounts (WhatsApp, Telegram, Signal…). */
        data object OnlyAppAccounts : Loaded
        /** A DAVx⁵ address book flagged read-only. */
        data object ReadOnlyBook : Loaded
        /** The provider could not be read (logged). */
        data object Failed : Loaded
    }

    /** The contact's first editable raw contact, or null (see [loadResult] for why). */
    fun load(contactId: Long): ContactDraft? = (loadResult(contactId) as? Loaded.Ok)?.draft

    /** True when [probe] (a query on [uri] asking for exactly these columns) is accepted by the provider. */
    private fun accepts(uri: android.net.Uri, cols: List<String>): Boolean =
        runCatching { resolver.query(uri, cols.toTypedArray(), "0", null, null)?.close(); true }.getOrDefault(false)

    fun loadResult(contactId: Long): Loaded = try {
        val raws = ArrayList<Raw>()
        var ringtone: String? = null
        // only columns every provider has; RAW_CONTACT_IS_READ_ONLY is rejected on some devices, so it is never asked
        val rawCols = ContactAccountPolicy.tolerantProjection(
            listOf(RawContacts._ID, RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME), listOf(RawContacts.CUSTOM_RINGTONE)) { accepts(RawContacts.CONTENT_URI, it) }
        val hasRing = RawContacts.CUSTOM_RINGTONE in rawCols
        resolver.query(RawContacts.CONTENT_URI, rawCols.toTypedArray(),
            "${RawContacts.CONTACT_ID} = ? AND ${RawContacts.DELETED} = 0", arrayOf(contactId.toString()), null)?.use { c ->
            while (c.moveToNext()) { raws += Raw(c.getLong(0), c.getString(1), c.getString(2)); if (hasRing && ringtone == null) ringtone = c.getString(3) }
        }
        // optional: Data.IS_READ_ONLY (a real column of the Data table), read on its own so a failure costs nothing
        val dataRo = HashMap<Long, Boolean>()
        runCatching {
            resolver.query(Data.CONTENT_URI, arrayOf(Data.RAW_CONTACT_ID, Data.IS_READ_ONLY),
                "${Data.RAW_CONTACT_ID} IN (${raws.joinToString(",") { it.id.toString() }})", null, null)?.use { c ->
                while (c.moveToNext()) { val id = c.getLong(0); dataRo[id] = (dataRo[id] ?: true) && c.getInt(1) == 1 }
            }
        }
        val infos = raws.map { ContactAccountPolicy.RawInfo(it.id, ContactAccount(it.type, it.name), dataRo[it.id]) }
        val decision = ContactAccountPolicy.pick(infos, accounts().toSet())
        android.util.Log.i("EriPhone", ContactAccountPolicy.logLine(infos, decision))
        when (decision) {
            ContactAccountPolicy.Pick.OnlyAppAccounts -> Loaded.OnlyAppAccounts
            ContactAccountPolicy.Pick.ReadOnlyBook -> Loaded.ReadOnlyBook
            is ContactAccountPolicy.Pick.Editable -> {
                val pick = raws.first { it.id == decision.raw.id }
                val rows = ArrayList<DataRow>()
                var hasPhoto = false
                var preview: ByteArray? = null
                resolver.query(Data.CONTENT_URI, arrayOf(Data._ID, Data.MIMETYPE) + cols.toTypedArray() + arrayOf(Photo.PHOTO),
                    "${Data.RAW_CONTACT_ID} = ?", arrayOf(pick.id.toString()), null)?.use { c ->
                    while (c.moveToNext()) {
                        val mime = c.getString(1)
                        if (mime == Photo.CONTENT_ITEM_TYPE) { hasPhoto = true; preview = runCatching { c.getBlob(2 + cols.size) }.getOrNull(); continue }
                        if (mime !in Mime.ALL) continue
                        val v = cols.mapIndexedNotNull { i, col -> runCatching { c.getString(2 + i) }.getOrNull()?.let { col to it } }.toMap()
                        rows += DataRow(mime, v, c.getLong(0))
                    }
                }
                if (rows.none { it.mime == Mime.NAME }) rows.add(0, DataRow(Mime.NAME))
                Loaded.Ok(ContactDraft(rows, rawId = pick.id, contactId = contactId, account = ContactAccount(pick.type, pick.name),
                    hasPhoto = hasPhoto, photoPreview = preview, ringtone = ringtone))
            }
        }
    } catch (e: Exception) {
        android.util.Log.w("EriPhone", "contact load failed", e)
        Loaded.Failed
    }

    /** Saves [after] (a new contact when [before] is null). True on success. */
    fun save(before: ContactDraft?, after: ContactDraft): Boolean = runCatching {
        val ops = ArrayList<ContentProviderOperation>()
        val raw = after.rawId
        if (raw == null) {
            ops += ContentProviderOperation.newInsert(RawContacts.CONTENT_URI)
                .withValue(RawContacts.ACCOUNT_TYPE, after.account?.type)
                .withValue(RawContacts.ACCOUNT_NAME, after.account?.name)
                .build()
        }
        fun insert(): ContentProviderOperation.Builder {
            val b = ContentProviderOperation.newInsert(Data.CONTENT_URI)
            return if (raw == null) b.withValueBackReference(Data.RAW_CONTACT_ID, 0) else b.withValue(Data.RAW_CONTACT_ID, raw)
        }
        // updates/deletes of existing rows MUST touch one row: the provider reports 0 (no exception) for a row that is
        // gone or read-only, which used to read as a successful save
        val mustHit = HashSet<Int>()
        for (ch in ContactDiff.plan(before ?: ContactDraft(rows = emptyList()), after)) {
            if (ch !is Change.Insert) mustHit += ops.size
            ops += when (ch) {
                is Change.Delete -> ContentProviderOperation.newDelete(ContentUris.withAppendedId(Data.CONTENT_URI, ch.rowId)).build()
                is Change.Update -> ContentProviderOperation.newUpdate(ContentUris.withAppendedId(Data.CONTENT_URI, ch.rowId))
                    .withValues(values(ch.values)).build()
                is Change.Insert -> insert().withValue(Data.MIMETYPE, ch.mime).withValues(values(ch.values)).build()
            }
        }
        // photo: the old row goes, the new JPEG is one Photo row (DAVx⁵ uploads it as the vCard PHOTO)
        if (after.photo != null || after.removePhoto) {
            if (raw != null) ops += ContentProviderOperation.newDelete(Data.CONTENT_URI)
                .withSelection("${Data.RAW_CONTACT_ID} = ? AND ${Data.MIMETYPE} = ?", arrayOf(raw.toString(), Photo.CONTENT_ITEM_TYPE)).build()
            after.photo?.let { ops += insert().withValue(Data.MIMETYPE, Photo.CONTENT_ITEM_TYPE).withValue(Photo.PHOTO, it).build() }
        }
        val res = if (ops.isNotEmpty()) resolver.applyBatch(ContactsContract.AUTHORITY, ops) else emptyArray()
        mustHit.forEach { i -> if (res.getOrNull(i)?.count == 0) error("row not written (op $i): gone or read-only") }
        val rawId = raw ?: res.firstOrNull()?.uri?.let { ContentUris.parseId(it) }
        // the contact's ringtone (null = the phone's default)
        if (after.ringtone != before?.ringtone) rawId?.let { id ->
            resolver.update(ContentUris.withAppendedId(RawContacts.CONTENT_URI, id),
                ContentValues().apply { after.ringtone?.let { put(RawContacts.CUSTOM_RINGTONE, it) } ?: putNull(RawContacts.CUSTOM_RINGTONE) }, null, null)
        }
        if (raw == null) remember(after.account)
        true
    }.onFailure { android.util.Log.w("EriPhone", "contact save failed", it) }.getOrDefault(false)

    /** Deletes the whole contact (all its raw contacts; synced accounts delete it upstream too). */
    fun delete(contactId: Long): Boolean = runCatching {
        resolver.delete(ContentUris.withAppendedId(ContactsContract.Contacts.CONTENT_URI, contactId), null, null) > 0
    }.getOrDefault(false)

    private fun values(v: Map<String, String>) = ContentValues().apply {
        v.forEach { (k, x) -> if (x.isEmpty()) putNull(k) else put(k, x) }
    }
}

/** Gathers the provider's account facts (no permission beyond READ_CONTACTS) and hands them to [ContactAccounts.collect]. */
internal class Collected(val accounts: List<ContactAccount>, val counts: Map<ContactAccount, Int>)

internal fun collectAccounts(resolver: ContentResolver, syncAdapters: () -> List<String>): Collected {
    val seen = LinkedHashMap<ContactAccount, IntArray>()
    runCatching {
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME),
            "${RawContacts.DELETED} = 0", null, null)?.use { c ->
            while (c.moveToNext()) {
                val n = seen.getOrPut(ContactAccount(c.getString(0), c.getString(1))) { IntArray(2) }
                n[0]++
            }
        }
    }
    // an empty address book has no raw contact yet, but it has settings and/or groups
    val known = LinkedHashSet<ContactAccount>()
    runCatching {
        resolver.query(ContactsContract.Settings.CONTENT_URI, arrayOf(ContactsContract.Settings.ACCOUNT_TYPE, ContactsContract.Settings.ACCOUNT_NAME), null, null, null)?.use { c ->
            while (c.moveToNext()) c.getString(0)?.let { known += ContactAccount(it, c.getString(1)) }
        }
    }
    runCatching {
        resolver.query(ContactsContract.Groups.CONTENT_URI, arrayOf(ContactsContract.Groups.ACCOUNT_TYPE, ContactsContract.Groups.ACCOUNT_NAME),
            "${ContactsContract.Groups.DELETED} = 0", null, null)?.use { c ->
            while (c.moveToNext()) c.getString(0)?.let { known += ContactAccount(it, c.getString(1)) }
        }
    }
    val upload = runCatching { syncAdapters().toSet() }.getOrDefault(emptySet())
    return Collected(ContactAccounts.collect(seen.map { (a, n) -> ContactAccounts.Seen(a, n[0], n[1]) }, known, upload), seen.mapValues { it.value[0] })
}
