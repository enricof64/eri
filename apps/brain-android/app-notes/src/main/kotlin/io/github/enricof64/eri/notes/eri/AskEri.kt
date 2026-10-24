package io.github.enricof64.eri.notes.eri

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.core.net.toUri
import io.github.enricof64.eri.shared.nav.BrainRoute

/**
 * «Ask the assistant about this note»: opens the chat app on a NEW chat with
 * the note already in the composer (`brain://chat` + `EXTRA_TEXT`, explicit
 * package). The user writes the question and sends: nothing is sent for them.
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

    /** The explicit intent for [chatPackage]; [open] tells whether it could start. */
    fun intent(chatPackage: String, draft: String): Intent =
        Intent(Intent.ACTION_VIEW, "${BrainRoute.SCHEME}://chat".toUri())
            .setPackage(chatPackage)
            .putExtra(Intent.EXTRA_TEXT, draft)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    fun isInstalled(context: Context, chatPackage: String): Boolean =
        context.packageManager.getLaunchIntentForPackage(chatPackage) != null

    fun open(context: Context, chatPackage: String, draft: String): Boolean = try {
        context.startActivity(intent(chatPackage, draft))
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }
}
