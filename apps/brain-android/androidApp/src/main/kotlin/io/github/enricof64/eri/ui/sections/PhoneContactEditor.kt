// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.ContactsContract

/**
 * Hands over to the phone's OWN contact editor for names and numbers: the person page never edits them (the address book is the
 * phone's). The contact is found by name; with exactly one match it is edited, with none or several (or without the contacts
 * permission) the editor opens on «insert or edit» with the name filled in, and the person picks.
 */
object PhoneContactEditor {
    /** The `ACTION_EDIT` / `ACTION_INSERT_OR_EDIT` intent for [name]; [lookupUri] = the one contact found, or null. */
    internal fun intent(name: String, lookupUri: Uri?): Intent =
        if (lookupUri != null) Intent(Intent.ACTION_EDIT).setDataAndType(lookupUri, ContactsContract.Contacts.CONTENT_ITEM_TYPE)
        else Intent(Intent.ACTION_INSERT_OR_EDIT).setType(ContactsContract.Contacts.CONTENT_ITEM_TYPE).putExtra(ContactsContract.Intents.Insert.NAME, name)

    private fun find(context: Context, name: String): Uri? = try {
        context.contentResolver.query(
            Uri.withAppendedPath(ContactsContract.Contacts.CONTENT_FILTER_URI, Uri.encode(name)),
            arrayOf(ContactsContract.Contacts._ID, ContactsContract.Contacts.LOOKUP_KEY), null, null, null,
        )?.use { c ->
            if (c.count == 1 && c.moveToFirst()) ContactsContract.Contacts.getLookupUri(c.getLong(0), c.getString(1)) else null
        }
    } catch (_: SecurityException) { null } catch (_: RuntimeException) { null }

    fun open(context: Context, name: String): Boolean {
        val i = intent(name, find(context, name))
        if (context !is Activity) i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching { context.startActivity(i) }.isSuccess
    }
}
