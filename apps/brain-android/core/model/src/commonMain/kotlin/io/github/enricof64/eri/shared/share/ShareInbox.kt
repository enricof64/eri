// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.share

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * iOS share extensions (SPEC §470): a share extension cannot open its app and must not do networking in its 120 MB process, so it
 * writes what was shared into the App Group container, `Inbox/<app>/<uuid>/` (the files, then `manifest.json` last), and the app
 * drains the folder when it comes to the front. This is the pure half: reading the manifest and turning it into what each app does
 * with it, with the same semantics as Android's `ACTION_SEND` (`MainActivity.sharedText` of ERI Note, the first line of ERI Task's
 * quick add, `ShareParser` + `ShareMessage` of ERI Chat). The disk half is `AppGroupInbox` (`:core:network`, iosMain).
 */
@Serializable
data class ShareManifest(
    val v: Int = 1,
    /** `chat`, `note`, `task` or `files`: the folder it was written for. */
    val app: String = "",
    /** Epoch seconds, when the person tapped Post. */
    val createdAt: Long = 0,
    /** Shared text; a shared link arrives here too (the extension puts the URL in it), like Android's EXTRA_TEXT. */
    val text: String? = null,
    val subject: String? = null,
    /** What the person typed in the share sheet's own field (the Chat prompt). */
    val note: String? = null,
    val files: List<ShareManifestFile> = emptyList(),
)

@Serializable
data class ShareManifestFile(
    /** Name of the copy inside the share folder (made safe by the extension). */
    val file: String,
    /** The name to show and to send. */
    val name: String? = null,
    val mime: String? = null,
    val size: Long? = null,
)

/** What ERI Chat does with a share: the message text and the files (their `uri` is the path in the folder). */
data class ChatShare(val text: String, val files: List<ShareFile>, val rejected: List<Rejected>)

object ShareInbox {
    const val GROUP = "group.io.github.enricof64.eri"
    const val APP_CHAT = "chat"
    const val APP_NOTE = "note"
    const val APP_TASK = "task"
    /** ERI Files: files, pictures and links to send to a space (spec 1016). */
    const val APP_FILES = "files"
    const val MANIFEST = "manifest.json"

    /** A share nobody opened the app for in this long is forgotten (the app is not running, nothing else would delete it). */
    const val MAX_AGE_SECONDS = 3L * 24 * 3600
    /** Task title: the first line, at most this long (as Android's quick add). */
    const val TASK_TITLE_MAX = 300

    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    fun parse(text: String): ShareManifest? =
        runCatching { json.decodeFromString(ShareManifest.serializer(), text) }.getOrNull()?.takeIf { it.v == 1 }

    fun encode(m: ShareManifest): String = json.encodeToString(ShareManifest.serializer(), m)

    fun expired(m: ShareManifest, nowSeconds: Long): Boolean = nowSeconds - m.createdAt > MAX_AGE_SECONDS

    /** ERI Note: the subject as a `# heading` above the text, as Android; null when there is nothing to keep. */
    fun noteText(m: ShareManifest): String? {
        val text = m.text?.trim().orEmpty()
        val subject = m.subject?.trim().orEmpty()
        return when {
            text.isEmpty() && subject.isEmpty() -> null
            subject.isEmpty() || text.startsWith(subject) -> text
            text.isEmpty() -> subject
            else -> "# $subject\n\n$text"
        }
    }

    /** ERI Task: the first non-empty line, cut at [TASK_TITLE_MAX]; it goes into the quick-add line, the person confirms. */
    fun taskTitle(m: ShareManifest): String? =
        m.text?.trim()?.takeIf { it.isNotEmpty() }?.lines()?.first()?.take(TASK_TITLE_MAX)

    /** ERI Chat: the same limits and the same text as Android's sheet ([ShareParser], [ShareMessage]); null = nothing usable. */
    fun chatShare(m: ShareManifest, folder: String): ChatShare? {
        val input = ShareInput(
            action = ShareParser.ACTION_SEND_MULTIPLE,
            type = null,
            text = m.text,
            subject = m.subject,
            items = m.files.map { SharedItemInfo("${folder.trimEnd('/')}/${it.file}", it.name ?: it.file, it.mime, it.size) },
        )
        val p = ShareParser.parse(input)
        val text = ShareMessage.compose(m.note.orEmpty(), p)
        if (text.isBlank() && p.files.isEmpty()) return null
        return ChatShare(text, p.files, p.rejected)
    }
}
