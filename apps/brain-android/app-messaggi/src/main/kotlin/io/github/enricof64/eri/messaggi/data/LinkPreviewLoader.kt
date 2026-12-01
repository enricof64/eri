// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.domain.LinkPreview
import io.github.enricof64.eri.messaggi.domain.parseLinkPreview
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json

/** The one switch for link previews (Settings). On by default; the chat-level rules are in [io.github.enricof64.eri.messaggi.domain.linkPreviewAllowed]. */
class LinkPreviewPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_link_previews", Context.MODE_PRIVATE)

    var enabled: Boolean
        get() = prefs.getBoolean(KEY_ENABLED, true)
        set(value) { prefs.edit { putBoolean(KEY_ENABLED, value) } }

    private companion object {
        const val KEY_ENABLED = "enabled"
    }
}

/** «Show WhatsApp statuses» (default OFF): the WhatsApp Status Broadcast room is hidden from the chat list and never notifies. */
class StatusPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_status", Context.MODE_PRIVATE)
    private val _show = kotlinx.coroutines.flow.MutableStateFlow(prefs.getBoolean(KEY_SHOW, false))
    val showFlow: kotlinx.coroutines.flow.StateFlow<Boolean> = _show

    var showWhatsAppStatus: Boolean
        get() = _show.value
        set(value) { prefs.edit { putBoolean(KEY_SHOW, value) }; _show.value = value }

    private companion object { const val KEY_SHOW = "show_whatsapp_status" }
}

/**
 * Link previews through the person's OWN homeserver (`preview_url`): the app never contacts the linked
 * site, the server does, and the app only ever downloads the preview image the server already stored
 * (an `mxc://` file). Results are cached in memory and in a small file in the cache directory, so a
 * link is asked about once. A page with nothing to show, or a failure, is remembered for a while so the
 * server is not asked again on every recomposition; a server that has previews switched off (404) puts
 * the whole feature to sleep for [UNAVAILABLE_MILLIS].
 */
class LinkPreviewLoader(
    private val api: MatrixApi,
    private val session: MatrixSession,
    private val cacheFile: File? = null,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val lock = Any()
    private val positive = object : LinkedHashMap<String, LinkPreview>(MAX_ENTRIES, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, LinkPreview>?): Boolean = size > MAX_ENTRIES
    }
    private val negativeUntil = HashMap<String, Long>()
    private var unavailableUntil = 0L
    private var loadedFromDisk = false
    private val gate = Semaphore(2)

    /** The preview of [url], or `null` (nothing to show, server without previews, offline, no session). */
    suspend fun get(url: String): LinkPreview? {
        loadDiskOnce()
        synchronized(lock) {
            positive[url]?.let { return it }
            if (now() < unavailableUntil) return null
            if (now() < (negativeUntil[url] ?: 0L)) return null
        }
        val account = session.current() ?: return null
        val token = session.accessToken() ?: return null
        return gate.withPermit {
            synchronized(lock) { positive[url] }?.let { return@withPermit it }
            try {
                val preview = parseLinkPreview(url, api.previewUrl(account.homeserverUrl, token, url))
                synchronized(lock) {
                    if (preview != null) positive[url] = preview else negativeUntil[url] = now() + NO_PREVIEW_MILLIS
                }
                if (preview != null) saveDisk()
                preview
            } catch (e: MatrixApiException) {
                synchronized(lock) {
                    if (e.status == 404) unavailableUntil = now() + UNAVAILABLE_MILLIS else negativeUntil[url] = now() + FAILURE_MILLIS
                }
                null
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                synchronized(lock) { negativeUntil[url] = now() + FAILURE_MILLIS }
                null
            }
        }
    }

    private suspend fun loadDiskOnce() {
        val file = cacheFile ?: return
        if (synchronized(lock) { loadedFromDisk.also { loadedFromDisk = true } }) return
        withContext(Dispatchers.IO) {
            val list = runCatching { Json.decodeFromString(ListSerializer(LinkPreview.serializer()), file.readText()) }.getOrNull().orEmpty()
            synchronized(lock) { list.forEach { positive.putIfAbsent(it.url, it) } }
        }
    }

    private suspend fun saveDisk() {
        val file = cacheFile ?: return
        val snapshot = synchronized(lock) { positive.values.toList() }
        withContext(Dispatchers.IO) {
            runCatching { file.writeText(Json.encodeToString(ListSerializer(LinkPreview.serializer()), snapshot)) }
        }
    }

    private companion object {
        const val MAX_ENTRIES = 200
        const val NO_PREVIEW_MILLIS = 6L * 60 * 60 * 1000
        const val FAILURE_MILLIS = 2L * 60 * 1000
        const val UNAVAILABLE_MILLIS = 30L * 60 * 1000
    }
}
