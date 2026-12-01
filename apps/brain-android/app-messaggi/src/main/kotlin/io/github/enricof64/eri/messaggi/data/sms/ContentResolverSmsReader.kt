// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.content.ContentResolver
import android.content.Context
import android.database.ContentObserver
import android.database.Cursor
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Telephony
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.messaggi.domain.sms.SmsAddress

/**
 * Reads the Telephony provider (`content://sms`, and the text of `content://mms`) with `READ_SMS`.
 * Read-only: nothing here ever writes to the provider (this app is not, and cannot become, the
 * default SMS app: it declares no SMS_DELIVER receiver).
 *
 * Provider quirks handled here, all documented in the AOSP `Telephony` contract:
 *  - `sms.date` is in milliseconds, `mms.date` is in SECONDS;
 *  - `sms.type`: 1 inbox, 2 sent, 3 draft (skipped), 4 outbox, 5 failed, 6 queued;
 *  - `mms.msg_box`: 1 inbox, 2 sent, 4 outbox (3 draft skipped);
 *  - MMS addresses live in `content://mms/<id>/addr` (type 137 = from, 151 = to) and the text in
 *    `content://mms/part` (`ct = text/plain`). A MMS with more than one other party (group MMS) is
 *    skipped: it would be a different conversation than any single-address key.
 * An MMS is parsed once and cached (it is immutable apart from `read`, refreshed on every pass).
 */
class ContentResolverSmsReader(context: Context, private val regionCc: () -> String) : SmsProviderReader {
    private val resolver: ContentResolver = context.applicationContext.contentResolver
    private val mmsCache = HashMap<Long, LocalSmsMessage?>()

    override fun readRecent(smsLimit: Int, mmsLimit: Int): List<LocalSmsMessage> {
        val out = ArrayList<LocalSmsMessage>()
        runCatching { out += readSms(selection = "$TYPE IN (1,2,4,5,6)", args = null, limit = smsLimit) }
        runCatching { out += readMms(selection = "$MSG_BOX IN (1,2,4)", args = null, limit = mmsLimit) }
        return out
    }

    override fun readThread(threadId: Long): List<LocalSmsMessage> {
        val out = ArrayList<LocalSmsMessage>()
        runCatching { out += readSms("$THREAD_ID = ? AND $TYPE IN (1,2,4,5,6)", arrayOf(threadId.toString()), limit = null) }
        runCatching { out += readMms("$THREAD_ID = ? AND $MSG_BOX IN (1,2,4)", arrayOf(threadId.toString()), limit = null) }
        return out
    }

    private fun query(uri: Uri, projection: Array<String>, selection: String?, args: Array<String>?, sort: String, limit: Int?): Cursor? {
        val bundle = Bundle().apply {
            if (selection != null) putString(ContentResolver.QUERY_ARG_SQL_SELECTION, selection)
            if (args != null) putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, args)
            putString(ContentResolver.QUERY_ARG_SQL_SORT_ORDER, sort)
            if (limit != null) putInt(ContentResolver.QUERY_ARG_LIMIT, limit)
        }
        return resolver.query(uri, projection, bundle, null)
    }

    private fun readSms(selection: String, args: Array<String>?, limit: Int?): List<LocalSmsMessage> {
        val cc = regionCc()
        val out = ArrayList<LocalSmsMessage>()
        query(
            Telephony.Sms.CONTENT_URI,
            arrayOf("_id", THREAD_ID, "address", "body", "date", "date_sent", TYPE, "read", "sub_id"),
            selection, args, "date DESC", limit,
        )?.use { c ->
            // Newest first; the cap is repeated here in case the provider ignores QUERY_ARG_LIMIT.
            while (c.moveToNext() && (limit == null || out.size < limit)) {
                val address = c.getString(2)?.trim().orEmpty()
                val key = SmsAddress.key(address, cc) ?: continue
                val type = c.getInt(6)
                val dateSent = c.getLong(5).takeIf { it > 0 }
                out += LocalSmsMessage(
                    id = "sms:${c.getLong(0)}", threadId = c.getLong(1), address = address, key = key,
                    body = c.getString(3).orEmpty(), timestampMillis = c.getLong(4),
                    sentTimestampMillis = if (type == 1) dateSent else null,
                    outgoing = type != 1, read = c.getInt(7) != 0,
                    subscriptionId = c.getInt(8).takeIf { it >= 0 }, failed = type == 5,
                )
            }
        }
        return out
    }

    private fun readMms(selection: String, args: Array<String>?, limit: Int?): List<LocalSmsMessage> {
        val cc = regionCc()
        val out = ArrayList<LocalSmsMessage>()
        val rows = ArrayList<LongArray>() // id, thread, boxType, dateSec, read, sub, dateSentSec
        query(
            Telephony.Mms.CONTENT_URI, arrayOf("_id", THREAD_ID, MSG_BOX, "date", "read", "sub_id", "date_sent"),
            selection, args, "date DESC", limit,
        )?.use { c ->
            while (c.moveToNext() && (limit == null || rows.size < limit)) rows += longArrayOf(c.getLong(0), c.getLong(1), c.getLong(2), c.getLong(3), c.getLong(4), c.getLong(5), c.getLong(6))
        }
        for (r in rows) {
            val id = r[0]
            val cached = if (mmsCache.containsKey(id)) mmsCache[id] else parseMms(id, r, cc).also { mmsCache[id] = it }
            if (cached != null) out += cached.copy(read = r[4] != 0L)
        }
        return out
    }

    private fun parseMms(id: Long, r: LongArray, cc: String): LocalSmsMessage? {
        val outgoing = r[2] != 1L
        var from: String? = null
        val to = ArrayList<String>()
        query(Uri.parse("content://mms/$id/addr"), arrayOf("address", "type"), null, null, "_id ASC", null)?.use { c ->
            while (c.moveToNext()) {
                val a = c.getString(0)?.trim().orEmpty()
                if (a.isEmpty() || a == "insert-address-token") continue
                when (c.getInt(1)) { 137 -> from = a; 151 -> to += a }
            }
        }
        val others = if (outgoing) to else listOfNotNull(from)
        if (others.size != 1) return null // group MMS (or no usable address): not a 1:1 conversation
        if (!outgoing && to.size > 1) return null // received by several people: a group
        val address = others[0]
        val key = SmsAddress.key(address, cc) ?: return null
        val text = StringBuilder()
        var hasMedia = false
        query(Uri.parse("content://mms/part"), arrayOf("ct", "text"), "mid = ?", arrayOf(id.toString()), "_id ASC", null)?.use { c ->
            while (c.moveToNext()) {
                val ct = c.getString(0).orEmpty()
                when {
                    ct == "text/plain" -> c.getString(1)?.let { if (text.isNotEmpty()) text.append('\n'); text.append(it) }
                    ct == "application/smil" -> Unit
                    ct.isNotEmpty() -> hasMedia = true
                }
            }
        }
        val sentSec = r[6].takeIf { it > 0 }
        return LocalSmsMessage(
            id = "mms:$id", threadId = r[1], address = address, key = key, body = text.toString(),
            timestampMillis = r[3] * 1000L, sentTimestampMillis = if (outgoing) null else sentSec?.let { it * 1000L },
            outgoing = outgoing, read = r[4] != 0L, subscriptionId = r[5].toInt().takeIf { it >= 0 },
            isMms = true, hasMedia = hasMedia,
        )
    }

    private companion object {
        const val THREAD_ID = "thread_id"
        const val TYPE = "type"
        const val MSG_BOX = "msg_box"
    }
}

/** `ContentObserver` on `content://mms-sms/` (SMS and MMS) and `content://sms`. */
class ContentObserverChangeSource(context: Context) : ProviderChangeSource {
    private val resolver = context.applicationContext.contentResolver

    override fun register(onChange: () -> Unit): () -> Unit {
        val observer = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) = onChange()
        }
        // Both trees: providers differ in which one they notify for an incoming SMS; the debounce in
        // LocalSmsRepository turns the double signal into one read.
        resolver.registerContentObserver(Telephony.MmsSms.CONTENT_URI, true, observer)
        resolver.registerContentObserver(Telephony.Sms.CONTENT_URI, true, observer)
        return { runCatching { resolver.unregisterContentObserver(observer) } }
    }
}
