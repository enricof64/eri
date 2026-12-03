// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.ContactsContract
import android.provider.ContactsContract.Contacts
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.ContactViews
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.phone.domain.RawRow

/**
 * p2.9 (SPEC §189.33): the contact page reads EVERY data row of the aggregated contact (all
 * its raw contacts), plus favourite, photo, group titles and accounts; and does the page's
 * own writes: favourite on/off, the vCard to share, the linked apps' intents.
 */
class ContactReader(context: Context) {
    private val app = context.applicationContext
    private val resolver = app.contentResolver
    private val cols = (1..14).map { "data$it" }

    private fun can(p: String) = app.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    fun read(contactId: Long): ContactView? {
        if (contactId < 0 || !can(Manifest.permission.READ_CONTACTS)) return null
        return runCatching {
            var lookup: String? = null
            var name = ""
            var starred = false
            var photo: String? = null
            resolver.query(ContentUris.withAppendedId(Contacts.CONTENT_URI, contactId),
                arrayOf(Contacts.LOOKUP_KEY, Contacts.DISPLAY_NAME_PRIMARY, Contacts.STARRED, Contacts.PHOTO_URI), null, null, null)?.use { c ->
                if (!c.moveToFirst()) return null
                lookup = c.getString(0); name = c.getString(1).orEmpty(); starred = c.getInt(2) == 1; photo = c.getString(3)
            }
            val accountOf = HashMap<Long, String?>()
            val accounts = ArrayList<Pair<String?, String?>>()
            resolver.query(RawContacts.CONTENT_URI, arrayOf(RawContacts._ID, RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME),
                "${RawContacts.CONTACT_ID} = ? AND ${RawContacts.DELETED} = 0", arrayOf(contactId.toString()), null)?.use { c ->
                while (c.moveToNext()) { accountOf[c.getLong(0)] = c.getString(1); accounts += c.getString(1) to c.getString(2) }
            }
            val rows = ArrayList<RawRow>()
            resolver.query(Data.CONTENT_URI, arrayOf(Data._ID, Data.MIMETYPE, Data.RAW_CONTACT_ID) + cols.toTypedArray(),
                "${Data.CONTACT_ID} = ?", arrayOf(contactId.toString()), null)?.use { c ->
                while (c.moveToNext()) {
                    val v = cols.mapIndexedNotNull { i, col -> runCatching { c.getString(3 + i) }.getOrNull()?.let { col to it } }.toMap()
                    rows += RawRow(c.getLong(0), c.getString(1).orEmpty(), v, accountOf[c.getLong(2)])
                }
            }
            val groups = HashMap<String, String>()
            resolver.query(ContactsContract.Groups.CONTENT_URI, arrayOf(ContactsContract.Groups._ID, ContactsContract.Groups.TITLE),
                "${ContactsContract.Groups.DELETED} = 0", null, null)?.use { c ->
                while (c.moveToNext()) c.getString(1)?.let { groups[c.getLong(0).toString()] = it }
            }
            ContactViews.from(contactId, lookup, name, rows, accounts, groups, starred, photo,
                cloneAvailable = WhatsAppClone.find(app) != null)
        }.getOrNull()
    }

    /** False = not written (no WRITE_CONTACTS, the provider refused, no such contact): the caller says so, never silently. */
    fun setStarred(contactId: Long, on: Boolean): Boolean = can(Manifest.permission.WRITE_CONTACTS) && runCatching {
        resolver.update(ContentUris.withAppendedId(Contacts.CONTENT_URI, contactId),
            ContentValues().apply { put(Contacts.STARRED, if (on) 1 else 0) }, null, null) > 0
    }.onFailure { android.util.Log.w("EriPhone", "setStarred refused", it) }.getOrDefault(false)

    /** «Condividi contatto»: the system's own vCard of the contact (every account's data). */
    fun shareIntent(v: ContactView): Intent? = v.lookupKey?.let { key ->
        Intent.createChooser(Intent(Intent.ACTION_SEND).setType(Contacts.CONTENT_VCARD_TYPE)
            .putExtra(Intent.EXTRA_STREAM, Uri.withAppendedPath(Contacts.CONTENT_VCARD_URI, key))
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null)
    }

    /** The linked app's own row, opened in that exact app (message / voice / video). */
    fun linkedIntent(a: LinkedApp, rowId: Long): Intent? {
        val mime = a.mimes[rowId] ?: return null
        return Intent(Intent.ACTION_VIEW).setDataAndType(ContentUris.withAppendedId(Data.CONTENT_URI, rowId), mime)
            .setPackage(a.packageName).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
