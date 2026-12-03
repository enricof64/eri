// SPDX-License-Identifier: AGPL-3.0-only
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
private data class Raw(val id: Long, val type: String?, val name: String?, val readOnly: Boolean)

class ContactsWriter(context: Context) {
    private val app = context.applicationContext
    private val resolver: ContentResolver = app.contentResolver
    private val prefs = app.getSharedPreferences("phone_contacts_editor", Context.MODE_PRIVATE)
    private val cols = (1..14).map { "data$it" }

    fun canWrite() = app.checkSelfPermission(Manifest.permission.WRITE_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** Accounts that hold contacts and accept new ones (local first). */
    fun accounts(): List<ContactAccount> = collectAccounts(resolver, syncAdapters = {
        ContentResolver.getSyncAdapterTypes().filter { it.authority == ContactsContract.AUTHORITY && it.supportsUploading() }.map { it.accountType }
    })

    /** The account a new contact starts in: the last used, else DAVx⁵ (§189.24). */
    fun defaultAccount(accounts: List<ContactAccount>): ContactAccount? {
        val last = prefs.getString("last_type", null)?.let { ContactAccount(it.ifEmpty { null }, prefs.getString("last_name", null)) }
        return ContactAccounts.default(accounts, last)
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

    /** The contact's first editable raw contact, as rows of the known mimetypes (with their ids). */
    fun load(contactId: Long): ContactDraft? = runCatching {
        val raws = ArrayList<Raw>()
        var ringtone: String? = null
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts._ID, RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME, RawContacts.CUSTOM_RINGTONE, RawContacts.RAW_CONTACT_IS_READ_ONLY),
            "${RawContacts.CONTACT_ID} = ? AND ${RawContacts.DELETED} = 0", arrayOf(contactId.toString()), null)?.use { c ->
            while (c.moveToNext()) { raws += Raw(c.getLong(0), c.getString(1), c.getString(2), c.getInt(4) == 1); if (ringtone == null) ringtone = c.getString(3) }
        }
        // prefer a raw contact that WhatsApp & co. did not write (theirs are read-only)
        // and one that is not read-only (a read-only DAVx⁵ book, say): the first WRITABLE raw contact of a multi-account contact
        val writable = accounts().toSet()
        // never a read-only raw contact (WhatsApp's, a read-only book): applyBatch "succeeds" on it with 0 rows touched,
        // which is exactly an edit that silently does nothing. No editable raw contact = no editor (the caller says so).
        val pick = raws.firstOrNull { !it.readOnly && ContactAccount(it.type, it.name) in writable && it.type?.startsWith("com.whatsapp") != true }
            ?: raws.firstOrNull { !it.readOnly && it.type?.startsWith("com.whatsapp") != true } ?: return null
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
        ContactDraft(rows, rawId = pick.id, contactId = contactId, account = ContactAccount(pick.type, pick.name),
            hasPhoto = hasPhoto, photoPreview = preview, ringtone = ringtone)
    }.onFailure { android.util.Log.w("EriPhone", "contact load failed", it) }.getOrNull()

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
internal fun collectAccounts(resolver: ContentResolver, syncAdapters: () -> List<String>): List<ContactAccount> {
    val seen = LinkedHashMap<ContactAccount, IntArray>()
    runCatching {
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME, RawContacts.RAW_CONTACT_IS_READ_ONLY),
            "${RawContacts.DELETED} = 0", null, null)?.use { c ->
            while (c.moveToNext()) {
                val n = seen.getOrPut(ContactAccount(c.getString(0), c.getString(1))) { IntArray(2) }
                n[0]++; if (c.getInt(2) == 1) n[1]++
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
    return ContactAccounts.collect(seen.map { (a, n) -> ContactAccounts.Seen(a, n[0], n[1]) }, known, upload)
}
