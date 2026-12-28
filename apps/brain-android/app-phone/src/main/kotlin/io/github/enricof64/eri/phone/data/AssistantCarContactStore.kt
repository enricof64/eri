// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentProviderOperation
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.ContactsContract.CommonDataKinds.Photo
import android.provider.ContactsContract.CommonDataKinds.StructuredName
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import android.util.Log
import io.github.enricof64.eri.phone.domain.AssistantCarContact
import java.io.ByteArrayOutputStream

/**
 * The assistant as ONE starred contact in the device address book, for the car (see [AssistantCarContact]). Lives in the
 * phone-only (null) account: no sync adapter ever uploads it to a server. Found again by `SOURCE_ID` (ours), never by name.
 * Only [AssistantCarSync] calls this, and only while the person has the opt-in on.
 */
class AssistantCarContactStore(context: Context) {
    private val app = context.applicationContext
    private val resolver = app.contentResolver

    fun canWrite() = app.checkSelfPermission(Manifest.permission.WRITE_CONTACTS) == PackageManager.PERMISSION_GRANTED &&
        app.checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** The contact as it is now, or null when there is none. */
    fun find(): AssistantCarContact.Existing? = runCatching {
        var id: Long? = null
        var starred = false
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts._ID, RawContacts.STARRED),
            "${RawContacts.SOURCE_ID} = ? AND ${RawContacts.DELETED} = 0", arrayOf(AssistantCarContact.SOURCE_ID), null)?.use { c ->
            if (c.moveToFirst()) { id = c.getLong(0); starred = c.getInt(1) == 1 }
        }
        val raw = id ?: return@runCatching null
        var name: String? = null
        var numberOk = false
        resolver.query(Data.CONTENT_URI, arrayOf(Data.MIMETYPE, Data.DATA1), "${Data.RAW_CONTACT_ID} = ?", arrayOf(raw.toString()), null)?.use { c ->
            while (c.moveToNext()) when (c.getString(0)) {
                StructuredName.CONTENT_ITEM_TYPE -> name = c.getString(1)
                Phone.CONTENT_ITEM_TYPE -> if (AssistantCarContact.isReserved(c.getString(1))) numberOk = true
            }
        }
        AssistantCarContact.Existing(raw, name, starred, numberOk)
    }.onFailure { Log.w(TAG, "find failed: ${it.javaClass.simpleName}") }.getOrNull()

    /**
     * The assistant's card as the SERVER made it (SPEC 1005): a contact whose unknown vCard properties carry `X-ERI-ASSISTANT:1`.
     * DAVx5 keeps the properties it has no column for in one data row (`x.davdroid/unknown-properties`); other sync apps may keep them
     * differently and then no card is found (the local contact is the fallback). Our own local contact is never taken for it.
     * Null without READ_CONTACTS or when there is none.
     */
    fun findSyncedCard(): AssistantCarContact.SyncedCard? = runCatching {
        if (app.checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) return@runCatching null
        var raw = -1L; var contact = -1L; var favourite = false
        resolver.query(Data.CONTENT_URI, arrayOf(Data.RAW_CONTACT_ID, Data.CONTACT_ID, Data.DATA1), "${Data.MIMETYPE} = ?", arrayOf(UNKNOWN_PROPS), null)?.use { c ->
            while (c.moveToNext()) {
                val text = c.getString(2).orEmpty()
                if (!text.contains("X-ERI-ASSISTANT:1")) continue
                raw = c.getLong(0); contact = c.getLong(1); favourite = text.contains("X-ERI-FAVORITE:1")
                break
            }
        }
        if (raw < 0) return@runCatching null
        // our own local contact has no such row, but be explicit
        resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts.SOURCE_ID), "${RawContacts._ID} = ?", arrayOf(raw.toString()), null)?.use { c ->
            if (c.moveToFirst() && c.getString(0) == AssistantCarContact.SOURCE_ID) return@runCatching null
        }
        val numbers = ArrayList<String>()
        resolver.query(Data.CONTENT_URI, arrayOf(Phone.NUMBER), "${Data.RAW_CONTACT_ID} = ? AND ${Data.MIMETYPE} = ?", arrayOf(raw.toString(), Phone.CONTENT_ITEM_TYPE), null)?.use { c ->
            while (c.moveToNext()) c.getString(0)?.let { numbers += it }
        }
        var starred = false
        resolver.query(ContactsContract.Contacts.CONTENT_URI, arrayOf(ContactsContract.Contacts.STARRED), "${ContactsContract.Contacts._ID} = ?", arrayOf(contact.toString()), null)?.use { c ->
            if (c.moveToFirst()) starred = c.getInt(0) == 1
        }
        AssistantCarContact.SyncedCard(contact, starred, favourite, numbers)
    }.onFailure { Log.w(TAG, "card lookup failed: ${it.javaClass.simpleName}") }.getOrNull()

    /** Stars the server's card (it carries `X-ERI-FAVORITE:1`). */
    fun starContact(contactId: Long): Boolean = runCatching {
        resolver.update(ContactsContract.Contacts.CONTENT_URI, ContentValues().apply { put(ContactsContract.Contacts.STARRED, 1) }, "${ContactsContract.Contacts._ID} = ?", arrayOf(contactId.toString())) > 0
    }.onFailure { Log.w(TAG, "star failed: ${it.javaClass.simpleName}") }.getOrDefault(false)

    /** Executes one decision of [AssistantCarContact.plan]; true when the address book ended up as asked. */
    fun apply(action: AssistantCarContact.Action): Boolean = runCatching {
        when (action) {
            AssistantCarContact.Action.None -> true
            is AssistantCarContact.Action.Create -> { create(action.name); Log.i(TAG, "contact created"); true }
            is AssistantCarContact.Action.Update -> { update(action.rawContactId, action.name); Log.i(TAG, "contact updated"); true }
            is AssistantCarContact.Action.Remove -> {
                resolver.delete(RawContacts.CONTENT_URI, "${RawContacts._ID} = ? AND ${RawContacts.SOURCE_ID} = ?",
                    arrayOf(action.rawContactId.toString(), AssistantCarContact.SOURCE_ID))
                Log.i(TAG, "contact removed"); true
            }
        }
    }.onFailure { Log.w(TAG, "apply failed: ${it.javaClass.simpleName}") }.getOrDefault(false)

    private fun create(name: String) {
        val ops = ArrayList<ContentProviderOperation>()
        ops += ContentProviderOperation.newInsert(RawContacts.CONTENT_URI)
            .withValue(RawContacts.ACCOUNT_TYPE, null).withValue(RawContacts.ACCOUNT_NAME, null)
            .withValue(RawContacts.SOURCE_ID, AssistantCarContact.SOURCE_ID)
            .withValue(RawContacts.STARRED, 1).build()
        ops += ContentProviderOperation.newInsert(Data.CONTENT_URI).withValueBackReference(Data.RAW_CONTACT_ID, 0)
            .withValue(Data.MIMETYPE, StructuredName.CONTENT_ITEM_TYPE).withValue(StructuredName.DISPLAY_NAME, name).build()
        ops += ContentProviderOperation.newInsert(Data.CONTENT_URI).withValueBackReference(Data.RAW_CONTACT_ID, 0)
            .withValue(Data.MIMETYPE, Phone.CONTENT_ITEM_TYPE).withValue(Phone.NUMBER, AssistantCarContact.RESERVED_NUMBER)
            .withValue(Phone.TYPE, Phone.TYPE_OTHER).build()
        icon()?.let { png ->
            ops += ContentProviderOperation.newInsert(Data.CONTENT_URI).withValueBackReference(Data.RAW_CONTACT_ID, 0)
                .withValue(Data.MIMETYPE, Photo.CONTENT_ITEM_TYPE).withValue(Photo.PHOTO, png).build()
        }
        resolver.applyBatch(ContactsContract.AUTHORITY, ops)
    }

    private fun update(raw: Long, name: String) {
        val ops = ArrayList<ContentProviderOperation>()
        ops += ContentProviderOperation.newUpdate(RawContacts.CONTENT_URI).withSelection("${RawContacts._ID} = ?", arrayOf(raw.toString()))
            .withValue(RawContacts.STARRED, 1).build()
        // rewrite the two rows we own (name, number); the photo row is left alone
        ops += ContentProviderOperation.newDelete(Data.CONTENT_URI)
            .withSelection("${Data.RAW_CONTACT_ID} = ? AND ${Data.MIMETYPE} IN (?, ?)", arrayOf(raw.toString(), StructuredName.CONTENT_ITEM_TYPE, Phone.CONTENT_ITEM_TYPE)).build()
        ops += ContentProviderOperation.newInsert(Data.CONTENT_URI).withValue(Data.RAW_CONTACT_ID, raw)
            .withValue(Data.MIMETYPE, StructuredName.CONTENT_ITEM_TYPE).withValue(StructuredName.DISPLAY_NAME, name).build()
        ops += ContentProviderOperation.newInsert(Data.CONTENT_URI).withValue(Data.RAW_CONTACT_ID, raw)
            .withValue(Data.MIMETYPE, Phone.CONTENT_ITEM_TYPE).withValue(Phone.NUMBER, AssistantCarContact.RESERVED_NUMBER)
            .withValue(Phone.TYPE, Phone.TYPE_OTHER).build()
        resolver.applyBatch(ContactsContract.AUTHORITY, ops)
    }

    /** The app icon as a 256 px PNG (the assistant's orb), or null if it cannot be drawn. */
    private fun icon(): ByteArray? = runCatching {
        val d = app.packageManager.getApplicationIcon(app.packageName)
        val bmp = Bitmap.createBitmap(256, 256, Bitmap.Config.ARGB_8888)
        d.setBounds(0, 0, 256, 256); d.draw(Canvas(bmp))
        ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
    }.getOrNull()

    private companion object { const val TAG = "EriCarContact"; const val UNKNOWN_PROPS = "x.davdroid/unknown-properties" }
}
