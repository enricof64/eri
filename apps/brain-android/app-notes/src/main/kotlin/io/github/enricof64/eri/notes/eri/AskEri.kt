// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.eri

import android.content.Context
import io.github.enricof64.eri.family.ChatHandoff

/**
 * «Ask the assistant about this note»: opens the chat app on a NEW chat with
 * the note already in the composer (`brain://chat` + `EXTRA_TEXT`, explicit
 * package, [ChatHandoff]). The user writes the question and sends: nothing is sent for them.
 */
object AskEri {
    /** A chat message is not a document: long notes are cut (the chat says so). */
    const val MAX_CHARS = 6_000

    /** The composer text: a header line from [header] ("About my note «%1$s»:"), then the note. */
    fun draft(title: String, content: String, header: String, truncatedMark: String): String {
        val body = content.trim()
        val cut = if (body.length > MAX_CHARS) body.take(MAX_CHARS).trimEnd() + "\n" + truncatedMark else body
        return header.format(title.ifBlank { "…" }) + "\n\n" + cut + "\n\n"
    }

    fun isInstalled(context: Context, chatPackage: String): Boolean = ChatHandoff.isInstalled(context, chatPackage)

    fun open(context: Context, chatPackage: String, draft: String): Boolean = ChatHandoff.open(context, chatPackage, draft)
}
