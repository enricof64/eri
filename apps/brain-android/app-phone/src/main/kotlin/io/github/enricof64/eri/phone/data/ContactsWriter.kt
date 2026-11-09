package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentProviderOperation
import android.content.ContentResolver
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Email
import android.provider.ContactsContract.CommonDataKinds.Note
import android.provider.ContactsContract.CommonDataKinds.Organization
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.ContactsContract.CommonDataKinds.StructuredName
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import io.github.enricof64.eri.phone.domain.Change
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDiff
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.EmailField
import io.github.enricof64.eri.phone.domain.Kind
import io.github.enricof64.eri.phone.domain.PhoneField
import io.github.enricof64.eri.phone.domain.PhoneLabel

/**
 * Writes the system address book (ContactsContract) for the in-app editor (SPEC §189.18),
 * instead of handing off to «App Manager / NovaDial / Rubrica». WRITE_CONTACTS is asked the
 * first time the editor saves. Whatever account the contact lives in (local, Google, DAVx⁵
 * for Nextcloud) syncs it as usual.
 */
class ContactsWriter(context: Context) {
    private val app = context.applicationContext
    private val resolver: ContentResolver = app.contentResolver

    fun canWrite() = app.checkSelfPermission(Manifest.permission.WRITE_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** Accounts that hold contacts and accept new ones (local first). */
    fun accounts(): List<ContactAccount> {
        val found = LinkedHashSet<ContactAccount>()
        runCatching {
            resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME),
                "${RawContacts.DELETED} = 0", null, null)?.use { c ->
                while (c.moveToNext()) found += ContactAccount(c.getString(0), c.getString(1))
            }
        }
        val upload = runCatching {
            ContentResolver.getSyncAdapterTypes().filter { it.authority == ContactsContract.AUTHORITY && it.supportsUploading() }
                .map { it.accountType }.toSet()
        }.getOrDefault(emptySet())
        return ContactAccounts.writable(found.toList(), upload)
    }

    /** The contact's first raw contact, as a draft with its Data row ids (for the diff). */
    fun load(contactId: Long): ContactDraft? = runCatching {
        val raws = ArrayList<Triple<Long, String?, String?>>()
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts._ID, RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME),
            "${RawContacts.CONTACT_ID} = ? AND ${RawContacts.DELETED} = 0", arrayOf(contactId.toString()), null)?.use { c ->
            while (c.moveToNext()) raws += Triple(c.getLong(0), c.getString(1), c.getString(2))
        }
        // prefer a raw contact that WhatsApp & co. did not write (theirs are read-only)
        val pick = raws.firstOrNull { it.second?.startsWith("com.whatsapp") != true } ?: raws.firstOrNull()
        val rawId = pick?.first
        val account = pick?.let { ContactAccount(it.second, it.third) }
        val raw = rawId ?: return null
        var d = ContactDraft(rawId = raw, account = account, phones = emptyList())
        resolver.query(Data.CONTENT_URI, arrayOf(Data._ID, Data.MIMETYPE, Data.DATA1, Data.DATA2, Data.DATA3),
            "${Data.RAW_CONTACT_ID} = ?", arrayOf(raw.toString()), null)?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                when (c.getString(1)) {
                    StructuredName.CONTENT_ITEM_TYPE -> d = d.copy(nameRowId = id, given = c.getString(3).orEmpty(), family = c.getString(4).orEmpty())
                    Phone.CONTENT_ITEM_TYPE -> d = d.copy(phones = d.phones + PhoneField(c.getString(2).orEmpty(), PhoneLabel.of(c.getInt(3)), id))
                    Email.CONTENT_ITEM_TYPE -> d = d.copy(emails = d.emails + EmailField(c.getString(2).orEmpty(), id))
                    Organization.CONTENT_ITEM_TYPE -> d = d.copy(companyRowId = id, company = c.getString(2).orEmpty())
                    Note.CONTENT_ITEM_TYPE -> d = d.copy(notesRowId = id, notes = c.getString(2).orEmpty())
                }
            }
        }
        if (d.phones.isEmpty()) d = d.copy(phones = listOf(PhoneField("")))
        d
    }.getOrNull()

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
        for (ch in ContactDiff.plan(before ?: ContactDraft(phones = emptyList()), after)) {
            ops += when (ch) {
                is Change.Delete -> ContentProviderOperation.newDelete(ContentUris.withAppendedId(Data.CONTENT_URI, ch.rowId)).build()
                is Change.Update -> values(ContentProviderOperation.newUpdate(ContentUris.withAppendedId(Data.CONTENT_URI, ch.rowId)), ch.kind, ch.values).build()
                is Change.Insert -> {
                    val b = ContentProviderOperation.newInsert(Data.CONTENT_URI)
                    if (raw == null) b.withValueBackReference(Data.RAW_CONTACT_ID, 0) else b.withValue(Data.RAW_CONTACT_ID, raw)
                    values(b.withValue(Data.MIMETYPE, mime(ch.kind)), ch.kind, ch.values).build()
                }
            }
        }
        if (ops.isNotEmpty()) resolver.applyBatch(ContactsContract.AUTHORITY, ops)
        true
    }.getOrDefault(false)

    /** Deletes the whole contact (all its raw contacts; synced accounts delete it upstream too). */
    fun delete(contactId: Long): Boolean = runCatching {
        resolver.delete(ContentUris.withAppendedId(ContactsContract.Contacts.CONTENT_URI, contactId), null, null) > 0
    }.getOrDefault(false)

    private fun mime(k: Kind) = when (k) {
        Kind.NAME -> StructuredName.CONTENT_ITEM_TYPE
        Kind.PHONE -> Phone.CONTENT_ITEM_TYPE
        Kind.EMAIL -> Email.CONTENT_ITEM_TYPE
        Kind.COMPANY -> Organization.CONTENT_ITEM_TYPE
        Kind.NOTE -> Note.CONTENT_ITEM_TYPE
    }

    private fun values(b: ContentProviderOperation.Builder, k: Kind, v: Map<String, String>) = when (k) {
        Kind.NAME -> b.withValue(StructuredName.GIVEN_NAME, v["given"]).withValue(StructuredName.FAMILY_NAME, v["family"])
            .withValue(StructuredName.DISPLAY_NAME, listOfNotNull(v["given"], v["family"]).filter { it.isNotBlank() }.joinToString(" "))
        Kind.PHONE -> b.withValue(Phone.NUMBER, v["number"]).withValue(Phone.TYPE, v["type"]?.toIntOrNull() ?: Phone.TYPE_MOBILE)
        Kind.EMAIL -> b.withValue(Email.ADDRESS, v["address"]).withValue(Email.TYPE, Email.TYPE_OTHER)
        Kind.COMPANY -> b.withValue(Organization.COMPANY, v["company"]).withValue(Organization.TYPE, Organization.TYPE_WORK)
        Kind.NOTE -> b.withValue(Note.NOTE, v["note"])
    }
}
