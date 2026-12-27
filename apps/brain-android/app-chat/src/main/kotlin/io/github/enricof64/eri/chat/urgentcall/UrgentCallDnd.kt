// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.ContactsContract
import androidx.core.content.ContextCompat

/** Can the assistant's call ring through Do Not Disturb right now? Decided from what Android lets any app read. */
enum class DndVerdict {
    /** Do Not Disturb is off. */
    NOT_ACTIVE,

    /** Calls are allowed from anyone, or the channel is set to override Do Not Disturb. */
    RINGS,

    /** Calls are allowed from contacts: the assistant needs to be a contact. */
    NEEDS_CONTACT,

    /** Calls are allowed from starred contacts: the assistant needs to be a starred contact. */
    NEEDS_STARRED_CONTACT,

    /** Do Not Disturb lets no call through (or only alarms). */
    BLOCKED,
}

/**
 * The address the assistant's contact and the call share. Android matches a call notification to a contact through the person's
 * URI; a `mailto:` address is the one kind that needs no real phone number. `.invalid` is reserved (RFC 2606): it can never be a
 * real mailbox, so nothing is ever sent to it.
 */
object UrgentCallDnd {
    const val CONTACT_EMAIL = "assistant@eri.invalid"
    val personUri: String = "mailto:$CONTACT_EMAIL"

    // Mirrors of the NotificationManager.Policy / interruption-filter constants, so the decision is plain JUnit.
    const val FILTER_ALL = 1
    const val FILTER_PRIORITY = 2
    const val SENDERS_ANY = 0
    const val SENDERS_CONTACTS = 1
    const val SENDERS_STARRED = 2

    /**
     * [filter] is `currentInterruptionFilter`; [callsAllowed] whether the policy's priority categories include calls;
     * [callSenders] its `priorityCallSenders`; [channelOverrides] whether the user let the call channel bypass Do Not Disturb.
     */
    fun verdict(filter: Int, callsAllowed: Boolean, callSenders: Int, channelOverrides: Boolean): DndVerdict = when {
        filter == FILTER_ALL || filter == 0 -> DndVerdict.NOT_ACTIVE
        channelOverrides -> DndVerdict.RINGS
        filter != FILTER_PRIORITY || !callsAllowed -> DndVerdict.BLOCKED
        callSenders == SENDERS_ANY -> DndVerdict.RINGS
        callSenders == SENDERS_CONTACTS -> DndVerdict.NEEDS_CONTACT
        else -> DndVerdict.NEEDS_STARRED_CONTACT
    }

    fun verdict(context: Context): DndVerdict {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return DndVerdict.NOT_ACTIVE
        val policy = nm.notificationPolicy
        return verdict(
            filter = nm.currentInterruptionFilter,
            callsAllowed = policy.priorityCategories and NotificationManager.Policy.PRIORITY_CATEGORY_CALLS != 0,
            callSenders = policy.priorityCallSenders,
            channelOverrides = channelOverrides(context),
        )
    }

    /** Whether the user switched «Override Do Not Disturb» on for the call channel (Android keeps that choice, not the app). */
    fun channelOverrides(context: Context): Boolean =
        context.getSystemService(NotificationManager::class.java)?.getNotificationChannel(UrgentCallNotifier.CHANNEL)?.canBypassDnd() ?: false

    /** The system «new contact» screen, prefilled. No permission: the person looks at it and saves it themselves. */
    fun addContactIntent(assistantName: String, note: String): Intent =
        Intent(Intent.ACTION_INSERT, ContactsContract.Contacts.CONTENT_URI)
            .putExtra(ContactsContract.Intents.Insert.NAME, assistantName)
            .putExtra(ContactsContract.Intents.Insert.EMAIL, CONTACT_EMAIL)
            .putExtra(ContactsContract.Intents.Insert.EMAIL_TYPE, ContactsContract.CommonDataKinds.Email.TYPE_OTHER)
            .putExtra(ContactsContract.Intents.Insert.NOTES, note)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    enum class ContactState { UNKNOWN, MISSING, PRESENT, STARRED }

    /**
     * Whether the contact exists and is starred. Only when the app already holds the contacts permission (the phone tools may have
     * asked for it): this screen never asks for it, and says nothing about the contact when it cannot look.
     */
    fun contactState(context: Context): ContactState {
        if (ContextCompat.checkSelfPermission(context, android.Manifest.permission.READ_CONTACTS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            return ContactState.UNKNOWN
        }
        return try {
            val uri = Uri.withAppendedPath(ContactsContract.CommonDataKinds.Email.CONTENT_FILTER_URI, Uri.encode(CONTACT_EMAIL))
            context.contentResolver.query(uri, arrayOf(ContactsContract.CommonDataKinds.Email.STARRED), null, null, null)?.use { c ->
                var found = false
                var starred = false
                while (c.moveToNext()) { found = true; if (c.getInt(0) != 0) starred = true }
                if (!found) ContactState.MISSING else if (starred) ContactState.STARRED else ContactState.PRESENT
            } ?: ContactState.UNKNOWN
        } catch (e: Exception) {
            ContactState.UNKNOWN
        }
    }
}
