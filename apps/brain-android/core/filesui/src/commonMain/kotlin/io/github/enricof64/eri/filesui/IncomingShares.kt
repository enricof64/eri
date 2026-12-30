// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.shared.share.ShareManifest
import kotlinx.coroutines.flow.Flow

/**
 * Where the files another app shared with ERI Files wait (iOS: the share extension's inbox in the App Group; Android has the share
 * intent instead). [ticks] emits once at the start and every time the app comes to the front; [take] hands over what arrived since
 * (the files are copied to private storage first, so a queued upload can run later) and empties the inbox of it.
 */
interface SharedFilesSource {
    val ticks: Flow<Unit>
    fun take(): List<IncomingFile>
}

/**
 * Shows "Send to ERI Files" (space and folder chooser, the same screen as the Android share sheet) while [source] has files waiting,
 * and [content] otherwise. Nothing is sent until the person chooses a folder.
 */
@Composable
fun IncomingSharesGate(source: SharedFilesSource?, env: FilesEnv, content: @Composable () -> Unit) {
    var waiting by remember { mutableStateOf<List<IncomingFile>>(emptyList()) }
    LaunchedEffect(source) {
        source?.ticks?.collect { val more = source.take(); if (more.isNotEmpty()) waiting = waiting + more }
    }
    if (waiting.isEmpty()) content() else ShareToFilesScreen(env, waiting) { waiting = emptyList() }
}

/** One thing a share leaves in the inbox, already checked: a file of the share folder, or a link to be saved as a small file. */
sealed class SharedItem {
    /** [file] is a plain file name inside the share folder, [name] the name it gets in the space. */
    class FileCopy(val file: String, val name: String, val size: Long) : SharedItem()
    class Link(val name: String, val bytes: ByteArray) : SharedItem()
}

/** The pure half of "share to ERI Files" (spec 1017): what a share manifest means for the upload queue. */
object SharedToFiles {
    /** At most this many things from one share (the extension caps the files; this guards a damaged manifest). */
    const val MAX_ITEMS = 50

    fun plan(m: ShareManifest): List<SharedItem> {
        val out = ArrayList<SharedItem>()
        for (f in m.files) {
            if (!isPlainComponent(f.file)) continue
            out += SharedItem.FileCopy(f.file, cleanName(f.name ?: f.file, f.file), f.size ?: -1L)
        }
        val urls = webUrls(m.text.orEmpty())
        for (u in urls) {
            val title = if (urls.size == 1) m.subject else null
            out += SharedItem.Link(linkName(u, title), linkContents(u).encodeToByteArray())
        }
        return out.take(MAX_ITEMS)
    }

    /** A name of the share folder is one path component: no separator, no dot-dot, nothing hidden. */
    fun isPlainComponent(s: String): Boolean =
        s.isNotEmpty() && s.length <= 255 && '/' !in s && '\\' !in s && '\u0000' !in s && !s.startsWith(".")

    /** A name safe for a path on the server: the last component, no control characters, never empty. */
    fun cleanName(raw: String, fallback: String = "file"): String {
        val last = raw.substringAfterLast('/').substringAfterLast('\\')
        val c = last.filter { it.code >= 32 && it.code != 127 }.trim().trimEnd('.').take(120)
        return c.ifEmpty { fallback.substringAfterLast('/').ifEmpty { "file" } }
    }

    /** The http(s) links in a shared text, one per line (a line with other words is not a link), in order, without repeats. */
    fun webUrls(text: String): List<String> =
        text.lines().map { it.trim() }.filter { isWebUrl(it) }.distinct()

    fun isWebUrl(s: String): Boolean {
        val lower = s.lowercase()
        val rest = when { lower.startsWith("https://") -> s.substring(8); lower.startsWith("http://") -> s.substring(7); else -> return false }
        return rest.isNotEmpty() && rest.none { it.isWhitespace() || it.code < 32 } && host(s).isNotEmpty()
    }

    /** The host of a web link, without a port, user part or "www."; empty when there is none. */
    fun host(url: String): String {
        val afterScheme = url.substringAfter("://", "")
        val authority = afterScheme.substringBefore('/').substringBefore('?').substringBefore('#')
        return authority.substringAfterLast('@').substringBefore(':').removePrefix("www.").lowercase()
    }

    /** "<title or host>.url" (two with the same name are numbered by the upload queue). */
    fun linkName(url: String, title: String?): String {
        val base = title.orEmpty().filter { it.code >= 32 && it.code != 127 && it !in "/\\:*?\"<>|" }.trim().trimEnd('.').take(120).ifEmpty { host(url).ifEmpty { "link" } }
        return "$base.url"
    }

    /** The Windows/macOS internet shortcut, which both open with a tap. */
    fun linkContents(url: String): String = "[InternetShortcut]\r\nURL=$url\r\n"
}
