// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.ContactsContract
import android.widget.Toast
import io.github.enricof64.eri.messaggi.R

/**
 * Opens Android's own native contact card for [phoneCandidate] (P3 feedback point 3: "tap the
 * contact name to open their contact card") — never a crash, and never a screen of our own: a
 * `PhoneLookup` query for the existing contact id/lookup key, then
 * `ACTION_VIEW` on [ContactsContract.Contacts.getLookupUri]. [phoneCandidate] can be `null`
 * (nothing phone-shaped was found for this room's other party — see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.otherPartyPhoneCandidate]'s doc,
 * increasingly common for a WhatsApp contact hidden behind a LID).
 *
 * Bug fix (real-device report: "clicco sul nome e non apre nessun contatto" — the LID case used
 * to be a silent no-op, indistinguishable from a broken tap): both the LID case and a missing
 * READ_CONTACTS grant now surface a [Toast] instead of doing nothing, same as the existing
 * "no matching contact" case below — tapping the title must always give SOME feedback.
 */
fun openNativeContactCard(context: Context, phoneCandidate: String?) {
    if (phoneCandidate == null) {
        Toast.makeText(context, context.getString(R.string.contact_hidden_by_whatsapp), Toast.LENGTH_SHORT).show()
        return
    }
    if (context.checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
        Toast.makeText(context, context.getString(R.string.contact_not_found), Toast.LENGTH_SHORT).show()
        return
    }
    runCatching {
        val lookupUri = Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(phoneCandidate))
        val match = context.contentResolver.query(
            lookupUri,
            arrayOf(ContactsContract.PhoneLookup._ID, ContactsContract.PhoneLookup.LOOKUP_KEY),
            null, null, null,
        )?.use { c -> if (c.moveToFirst()) c.getLong(0) to c.getString(1) else null }
        if (match == null) {
            Toast.makeText(context, context.getString(R.string.contact_not_found), Toast.LENGTH_SHORT).show()
        } else {
            val (id, lookupKey) = match
            context.startActivity(Intent(Intent.ACTION_VIEW, ContactsContract.Contacts.getLookupUri(id, lookupKey)))
        }
    }
}
