// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.MailErrorKind
import io.github.enricof64.eri.mail.OutgoingFile
import io.github.enricof64.eri.mailui.MailFilePicker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * The system's document chooser for attachments (`ACTION_OPEN_DOCUMENT`: the person picks, the app gets read access to exactly those files and no
 * storage permission). The classic request code is used, not the ActivityResult API: this activity is a FragmentActivity pinned to an old fragment
 * by BiometricPrompt, where that API is not safe. A file's bytes are read only when it goes up, off the main thread, and never more than [MAX_BYTES].
 */
internal class AndroidFilePicker(private val activity: MainActivity) : MailFilePicker {
    private var pending: ((List<OutgoingFile>) -> Unit)? = null

    @Suppress("DEPRECATION")
    override fun pick(onPicked: (List<OutgoingFile>) -> Unit) {
        pending = onPicked
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        try { activity.startActivityForResult(intent, MainActivity.REQ_PICK_FILE) } catch (e: android.content.ActivityNotFoundException) { pending = null }
    }

    /** The chooser answered; true when this was ours. */
    fun onResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        if (requestCode != MainActivity.REQ_PICK_FILE) return false
        val cb = pending; pending = null
        if (cb == null || resultCode != Activity.RESULT_OK || data == null) return true
        val uris = buildList {
            data.clipData?.let { c -> for (i in 0 until c.itemCount) add(c.getItemAt(i).uri) }
            data.data?.let { add(it) }
        }.distinct().take(MAX_FILES)
        cb(uris.map(::describe))
        return true
    }

    private fun describe(uri: Uri): OutgoingFile {
        var name = ""; var size = -1L
        activity.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                name = c.getString(0).orEmpty()
                if (!c.isNull(1)) size = c.getLong(1)
            }
        }
        if (name.isBlank()) name = uri.lastPathSegment?.substringAfterLast('/').orEmpty().ifBlank { "file" }
        return OutgoingFile(name, size) { read(uri) }
    }

    private suspend fun read(uri: Uri): ByteArray = withContext(Dispatchers.IO) {
        val input = activity.contentResolver.openInputStream(uri) ?: throw MailError(MailErrorKind.REFUSED, "mail.attach_unreadable")
        input.use { s ->
            val out = java.io.ByteArrayOutputStream()
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = s.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
                if (out.size() > MAX_BYTES) throw MailError(MailErrorKind.REFUSED, "mail.attach_size")
            }
            out.toByteArray()
        }
    }

    companion object {
        /** More than the server's own cap could ever be (its default is 20 MB in all): a file this big is refused before it is held in memory. */
        const val MAX_BYTES = 64 * 1024 * 1024
        const val MAX_FILES = 20
    }
}
