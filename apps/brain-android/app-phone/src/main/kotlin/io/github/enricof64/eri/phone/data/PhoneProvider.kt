package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CallLog
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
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
    fun contacts(): List<PhoneContact> {
        if (!has(Manifest.permission.READ_CONTACTS)) return emptyList()
        val byId = LinkedHashMap<Long, PhoneContact>()
        resolver.query(
            Phone.CONTENT_URI,
            arrayOf(Phone.CONTACT_ID, Phone.DISPLAY_NAME_PRIMARY, Phone.NUMBER, Phone.STARRED, Phone.PHOTO_THUMBNAIL_URI),
            null, null, "${Phone.DISPLAY_NAME_PRIMARY} COLLATE LOCALIZED ASC",
        )?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                val number = c.getString(2)?.trim().orEmpty()
                if (number.isEmpty()) continue
                val prev = byId[id]
                if (prev == null) {
                    byId[id] = PhoneContact(id, c.getString(1).orEmpty(), listOf(number), c.getInt(3) == 1, c.getString(4))
                } else if (prev.numbers.none { PhoneNumbers.same(it, number) || it == number }) {
                    byId[id] = prev.copy(numbers = prev.numbers + number)
                }
            }
        }
        return byId.values.toList()
    }

    fun recents(limit: Int = 300): List<RecentCall> {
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

    /** Is [pkg] installed (and visible: the manifest's <queries> lists the WhatsApp packages)? */
    fun installed(pkg: String): Boolean = runCatching { app.packageManager.getPackageInfo(pkg, 0); true }.getOrDefault(false)

    fun installedWhatsApps(): Set<String> = setOf("com.whatsapp", "com.whatsapp.w4b").filter { installed(it) }.toSet()

    /**
     * The «voice call» data row WhatsApp ([pkg]) wrote for [number] in its own raw
     * contacts (account type = the package). The mimetype is matched by suffix
     * (`…voip.call`) instead of hard-coding one, since WhatsApp Business uses
     * its own prefix. Null without the permission or if WhatsApp did not sync it.
     */
    fun whatsAppVoipRow(pkg: String, number: String): Long? {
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
