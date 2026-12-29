// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CallLog
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
import io.github.enricof64.eri.phone.domain.NumberEntry
import io.github.enricof64.eri.phone.domain.NumberOrder
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * The phone's own address book and call log (ContactsContract, CallLog).
 * Nothing leaves the phone from here: the Brain is asked about ONE number, the
 * one on screen, through the caller-card API (§189.5).
 */
class PhoneProvider(context: Context) {
    private val app = context.applicationContext
    private val resolver = app.contentResolver

    fun has(permission: String): Boolean =
        app.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    /** Every contact with at least one number, starred flag included. */
    fun contacts(): List<PhoneContact> = io.github.enricof64.eri.phone.domain.Safety.orElse(emptyList(),
        { android.util.Log.w("EriPhone", "contacts refused", it) }) { contactsUnsafe() }

    /** The number the person chose per contact; the first of [PhoneContact.numbers] is always the one to call. */
    val favouriteNumbers = FavouriteNumberStore(app)

    private fun contactsUnsafe(): List<PhoneContact> {
        if (!has(Manifest.permission.READ_CONTACTS)) return emptyList()
        class Acc(val name: String, val starred: Boolean, val photo: String?, val entries: ArrayList<NumberEntry> = ArrayList())
        val byId = LinkedHashMap<Long, Acc>()
        val assistantCard = io.github.enricof64.eri.phone.carcall.AssistantCarSync.cardContactId(app)
        resolver.query(
            Phone.CONTENT_URI,
            arrayOf(Phone.CONTACT_ID, Phone.DISPLAY_NAME_PRIMARY, Phone.NUMBER, Phone.STARRED, Phone.PHOTO_THUMBNAIL_URI, Phone.TYPE, Phone.IS_SUPER_PRIMARY),
            null, null, "${Phone.DISPLAY_NAME_PRIMARY} COLLATE LOCALIZED ASC",
        )?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                if (id == assistantCard) continue
                val number = c.getString(2)?.trim().orEmpty()
                if (number.isEmpty()) continue
                // the assistant's car contact is not a person: the Favourites tile already is the assistant
                if (io.github.enricof64.eri.phone.domain.AssistantCarContact.isReserved(number)) continue
                val acc = byId.getOrPut(id) { Acc(c.getString(1).orEmpty(), c.getInt(3) == 1, c.getString(4)) }
                acc.entries += NumberEntry(number, c.getInt(5), c.getInt(6) != 0)
            }
        }
        val nicknames = nicknamesUnsafe()
        return byId.map { (id, a) ->
            PhoneContact(id, a.name, NumberOrder.order(a.entries, favouriteNumbers.get(id)), a.starred, a.photo, nicknames[id])
        }
    }

    /**
     * The address book's Nickname field (the vCard NICKNAME that DAVx5 syncs), per contact: searched like the name and shown on the
     * contact page. A phone without the field, or a refusal, is simply no nicknames.
     */
    private fun nicknamesUnsafe(): Map<Long, String> {
        val out = HashMap<Long, String>()
        runCatching {
            resolver.query(
                ContactsContract.Data.CONTENT_URI,
                arrayOf(ContactsContract.Data.CONTACT_ID, ContactsContract.CommonDataKinds.Nickname.NAME),
                "${ContactsContract.Data.MIMETYPE} = ?",
                arrayOf(ContactsContract.CommonDataKinds.Nickname.CONTENT_ITEM_TYPE), null,
            )?.use { c ->
                while (c.moveToNext()) {
                    val n = c.getString(1)?.trim().orEmpty()
                    if (n.isNotEmpty()) out.putIfAbsent(c.getLong(0), n)
                }
            }
        }
        return out
    }

    fun recents(limit: Int = 300): List<RecentCall> = io.github.enricof64.eri.phone.domain.Safety.orElse(emptyList(),
        { android.util.Log.w("EriPhone", "call log refused", it) }) { recentsUnsafe(limit) }

    private fun recentsUnsafe(limit: Int): List<RecentCall> {
        if (!has(Manifest.permission.READ_CALL_LOG)) return emptyList()
        val out = ArrayList<RecentCall>()
        resolver.query(
            CallLog.Calls.CONTENT_URI.buildUpon().appendQueryParameter(CallLog.Calls.LIMIT_PARAM_KEY, limit.toString()).build(),
            arrayOf(CallLog.Calls._ID, CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME, CallLog.Calls.TYPE,
                CallLog.Calls.DATE, CallLog.Calls.DURATION, CallLog.Calls.PHONE_ACCOUNT_ID),
            null, null, "${CallLog.Calls.DATE} DESC",
        )?.use { c ->
            while (c.moveToNext()) {
                val kind = when (c.getInt(3)) {
                    CallLog.Calls.OUTGOING_TYPE -> RecentKind.OUTGOING
                    CallLog.Calls.MISSED_TYPE -> RecentKind.MISSED
                    CallLog.Calls.REJECTED_TYPE -> RecentKind.REJECTED
                    CallLog.Calls.BLOCKED_TYPE -> RecentKind.BLOCKED
                    else -> RecentKind.INCOMING
                }
                out += RecentCall(c.getLong(0), c.getString(1).orEmpty(), c.getString(2), kind, c.getLong(4), c.getLong(5), c.getString(6))
            }
        }
        return out
    }

    /**
     * WhatsApp calls the system itself logged («unified call history», Android 16.1+ / 17: a VoIP app that uses Jetpack
     * core-telecom and the call-back intent is logged by the system, and a dialer asks for those rows with the
     * `include_voip_calls` query parameter). Older systems ignore the parameter and return the normal log, so nothing
     * here is a «new» row and the list stays empty. Only rows whose calling account belongs to WhatsApp are taken (SPEC §1009).
     */
    fun whatsAppVoipRows(knownIds: Set<Long>, limit: Int = 300): List<RecentCall> = io.github.enricof64.eri.phone.domain.Safety.orElse(emptyList(),
        { android.util.Log.w("EriPhone", "voip call log refused", it) }) {
        if (!has(Manifest.permission.READ_CALL_LOG)) return@orElse emptyList()
        val out = ArrayList<RecentCall>()
        resolver.query(
            CallLog.Calls.CONTENT_URI.buildUpon().appendQueryParameter(CallLog.Calls.LIMIT_PARAM_KEY, limit.toString())
                .appendQueryParameter("include_voip_calls", "true").build(),
            arrayOf(CallLog.Calls._ID, CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME, CallLog.Calls.TYPE,
                CallLog.Calls.DATE, CallLog.Calls.DURATION, CallLog.Calls.PHONE_ACCOUNT_COMPONENT_NAME, CallLog.Calls.FEATURES),
            null, null, "${CallLog.Calls.DATE} DESC",
        )?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                val component = c.getString(6).orEmpty()
                if (id in knownIds || io.github.enricof64.eri.phone.domain.WaMissed.PACKAGES.none { component.startsWith(it) }) continue
                val kind = when (c.getInt(3)) {
                    CallLog.Calls.OUTGOING_TYPE -> RecentKind.OUTGOING
                    CallLog.Calls.MISSED_TYPE -> RecentKind.MISSED
                    CallLog.Calls.REJECTED_TYPE -> RecentKind.REJECTED
                    else -> RecentKind.INCOMING
                }
                out += RecentCall(id, c.getString(1).orEmpty(), c.getString(2), kind, c.getLong(4), c.getLong(5),
                    source = io.github.enricof64.eri.phone.domain.WaMissed.SOURCE,
                    video = (c.getInt(7) and CallLog.Calls.FEATURES_VIDEO) != 0)
            }
        }
        out
    }

    /**
     * Deletes call-log rows (WRITE_CALL_LOG). The call-log permissions are «hard
     * restricted» since Android 10: a sideloaded app may never get them unless it holds
     * the default-dialer role, which grants them. Returns the rows deleted, -1 = refused.
     */
    fun deleteCalls(ids: List<Long>): Int {
        if (!has(Manifest.permission.WRITE_CALL_LOG)) return -1
        return runCatching {
            if (ids.isEmpty()) 0 else resolver.delete(CallLog.Calls.CONTENT_URI,
                "${CallLog.Calls._ID} IN (${ids.joinToString(",") { "?" }})", ids.map { it.toString() }.toTypedArray())
        }.getOrDefault(-1)
    }

    fun deleteAllCalls(): Int {
        if (!has(Manifest.permission.WRITE_CALL_LOG)) return -1
        return runCatching { resolver.delete(CallLog.Calls.CONTENT_URI, null, null) }.getOrDefault(-1)
    }

    /**
     * Recenti seen (default dialer): missed calls marked read and the missed-call
     * notification cleared, as Samsung Phone does when its call log opens.
     */
    /** When Recenti was last looked at (epoch ms): the tab badge counts missed calls after it. Local, no numbers. */
    private val seenPrefs get() = app.getSharedPreferences("phone_missed_seen", Context.MODE_PRIVATE)
    var missedSeenAt: Long
        get() = runCatching { seenPrefs.getLong("seen_at", 0L) }.getOrDefault(0L)
        set(v) { runCatching { seenPrefs.edit().putLong("seen_at", v).apply() } }

    @android.annotation.SuppressLint("MissingPermission")
    fun markMissedSeen() {
        missedSeenAt = System.currentTimeMillis()
        io.github.enricof64.eri.phone.incall.CallNotifications.cancelMissed(app)
        if (has(Manifest.permission.WRITE_CALL_LOG)) runCatching {
            resolver.update(CallLog.Calls.CONTENT_URI, android.content.ContentValues().apply {
                put(CallLog.Calls.NEW, 0); put(CallLog.Calls.IS_READ, 1)
            }, "${CallLog.Calls.TYPE} = ? AND (${CallLog.Calls.NEW} = 1 OR ${CallLog.Calls.IS_READ} = 0)",
                arrayOf(CallLog.Calls.MISSED_TYPE.toString()))
        }
        runCatching { (app.getSystemService(Context.TELECOM_SERVICE) as android.telecom.TelecomManager).cancelMissedCallsNotification() }
    }

    /** «Aggiungi ai contatti»: the system's «new contact or add to an existing one», number pre-filled. */
    fun addContactIntent(number: String): android.content.Intent =
        android.content.Intent(android.content.Intent.ACTION_INSERT_OR_EDIT)
            .setType(ContactsContract.Contacts.CONTENT_ITEM_TYPE)
            .putExtra(ContactsContract.Intents.Insert.PHONE, number)
            .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)

    /** Is [number] in the address book? (PhoneLookup; false without the permission.) */
    fun isContact(number: String): Boolean {
        if (!has(Manifest.permission.READ_CONTACTS) || number.isBlank()) return false
        return runCatching {
            resolver.query(android.net.Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, android.net.Uri.encode(number)),
                arrayOf(ContactsContract.PhoneLookup._ID), null, null, null)?.use { it.moveToFirst() } ?: false
        }.getOrDefault(false)
    }

    /** §189.32: the address-book side of the contact page opened from a call (null = not a contact). */
    data class LocalDetails(val contactId: Long, val lookupKey: String?, val name: String, val numbers: List<String>,
                            val emails: List<String>, val photoUri: String?) {
        val editUri: android.net.Uri get() = ContactsContract.Contacts.getLookupUri(contactId, lookupKey)
            ?: android.content.ContentUris.withAppendedId(ContactsContract.Contacts.CONTENT_URI, contactId)
    }

    fun detailsFor(number: String): LocalDetails? {
        if (!has(Manifest.permission.READ_CONTACTS) || number.isBlank()) return null
        return runCatching {
            val head = resolver.query(android.net.Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, android.net.Uri.encode(number)),
                arrayOf(ContactsContract.PhoneLookup._ID, ContactsContract.PhoneLookup.LOOKUP_KEY, ContactsContract.PhoneLookup.DISPLAY_NAME,
                    ContactsContract.PhoneLookup.PHOTO_THUMBNAIL_URI), null, null, null)?.use {
                if (it.moveToFirst()) arrayOf(it.getLong(0).toString(), it.getString(1), it.getString(2), it.getString(3)) else null
            } ?: return null
            val id = head[0]!!.toLong()
            fun list(uri: android.net.Uri, col: String, idCol: String): List<String> =
                resolver.query(uri, arrayOf(col), "$idCol=?", arrayOf(id.toString()), null)?.use { c ->
                    buildList { while (c.moveToNext()) c.getString(0)?.trim()?.takeIf { it.isNotEmpty() }?.let { add(it) } }
                }.orEmpty().distinct()
            LocalDetails(id, head[1], head[2].orEmpty(),
                list(Phone.CONTENT_URI, Phone.NUMBER, Phone.CONTACT_ID),
                list(ContactsContract.CommonDataKinds.Email.CONTENT_URI, ContactsContract.CommonDataKinds.Email.ADDRESS,
                    ContactsContract.CommonDataKinds.Email.CONTACT_ID),
                head[3])
        }.getOrNull()
    }

    /** §189.30: the thumbnail of the contact with [number], or null (no permission, no photo). */
    fun photoFor(number: String): String? {
        if (!has(Manifest.permission.READ_CONTACTS) || number.isBlank()) return null
        return runCatching {
            resolver.query(android.net.Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, android.net.Uri.encode(number)),
                arrayOf(ContactsContract.PhoneLookup.PHOTO_THUMBNAIL_URI), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        }.getOrNull()
    }

    /** Is [pkg] installed (and visible: the manifest's <queries> lists the WhatsApp packages)? */
    fun installed(pkg: String): Boolean = runCatching { app.packageManager.getPackageInfo(pkg, 0); true }.getOrDefault(false)

    fun installedWhatsApps(): Set<String> = setOf("com.whatsapp", "com.whatsapp.w4b").filter { installed(it) }.toSet()

    /**
     * The «voice call» data row WhatsApp ([pkg]) wrote for [number] in its own raw
     * contacts (account type = the package). The mimetype is matched by suffix
     * (`…voip.call`) instead of hard-coding one, since WhatsApp Business uses
     * its own prefix. Null without the permission or if WhatsApp did not sync it.
     */
    fun whatsAppVoipRow(pkg: String, number: String): Long? =
        io.github.enricof64.eri.phone.domain.Safety.orElse(null) { voipRowUnsafe(pkg, number) }

    private fun voipRowUnsafe(pkg: String, number: String): Long? {
        if (!has(Manifest.permission.READ_CONTACTS)) return null
        val key = PhoneNumbers.matchKey(number) ?: return null
        resolver.query(
            ContactsContract.Data.CONTENT_URI,
            arrayOf(ContactsContract.Data._ID, ContactsContract.Data.MIMETYPE, ContactsContract.Data.DATA1, ContactsContract.Data.DATA3),
            "${ContactsContract.RawContacts.ACCOUNT_TYPE} = ? AND ${ContactsContract.Data.MIMETYPE} LIKE ?",
            arrayOf(pkg, "%voip.call"), null,
        )?.use { c ->
            while (c.moveToNext()) {
                // DATA1 = the WhatsApp id «<digits>@s.whatsapp.net»; DATA3 = the label with the number
                val jid = c.getString(2).orEmpty()
                val label = c.getString(3).orEmpty()
                if (PhoneNumbers.matchKey(jid.substringBefore('@')) == key || label.filter(Char::isDigit).endsWith(key)) {
                    return c.getLong(0)
                }
            }
        }
        return null
    }

    fun voipRowUri(id: Long) = ContentUris.withAppendedId(ContactsContract.Data.CONTENT_URI, id)

    /** The mimetype of a data row, needed by the VIEW intent. */
    fun mimeOf(id: Long): String? = resolver.getType(voipRowUri(id))
}
