// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.content.Context
import androidx.core.content.edit
import java.security.MessageDigest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Where the per-conversation read marks are kept (hashed key -> timestamp). */
interface ReadMarkStorage {
    fun load(): Map<String, Long>
    fun save(marks: Map<String, Long>)
}

/**
 * «Read up to T» per local SMS conversation, kept by THIS app only: Google Messages owns the
 * provider's `read` flag and this app is never the default SMS app, so it cannot (and does not)
 * write it. A local-only incoming message counts as unread when the provider says unread AND it is
 * newer than the mark. The persisted key is a SHA-256 prefix of the conversation key, never the
 * phone number itself; no message text is stored.
 */
class LocalSmsReadState(private val storage: ReadMarkStorage) {
    private val _marks = MutableStateFlow(storage.load())

    /** Emits on every change so the unified chat list recomputes its unread counts. */
    val marks: StateFlow<Map<String, Long>> = _marks.asStateFlow()

    fun readUpTo(key: String): Long = _marks.value[hash(key)] ?: 0L

    /** Never moves a mark backwards. */
    fun markRead(key: String, upToMillis: Long) {
        if (upToMillis <= readUpTo(key)) return
        val next = _marks.value + (hash(key) to upToMillis)
        _marks.value = next
        storage.save(next)
    }

    companion object {
        fun hash(key: String): String =
            MessageDigest.getInstance("SHA-256").digest(key.toByteArray()).take(12).joinToString("") { "%02x".format(it) }
    }
}

class PrefsReadMarkStorage(context: Context) : ReadMarkStorage {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_local_sms_read", Context.MODE_PRIVATE)

    override fun load(): Map<String, Long> = prefs.all.mapNotNull { (k, v) -> (v as? Long)?.let { k to it } }.toMap()

    override fun save(marks: Map<String, Long>) {
        prefs.edit { marks.forEach { (k, v) -> putLong(k, v) } }
    }
}
