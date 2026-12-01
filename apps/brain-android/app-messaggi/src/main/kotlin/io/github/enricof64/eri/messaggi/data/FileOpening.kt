// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import java.io.File

/**
 * Opens a downloaded `m.file` attachment (restyle stage 3, Part B point 2/3) with whatever app
 * the owner's device offers via "Apri con…" — the OS picks the viewer (a PDF reader, etc.), this app
 * never embeds one of its own.
 *
 * [sourceFile] is [MediaFileCache.fileFor]'s own cache file, named opaquely
 * `msg-<server>-<mediaId>` with NO extension (see that class's own doc) — this copies it into the
 * FileProvider's scoped `open/` subfolder under a real, sanitized filename first, for two
 * reasons: (1) [file_paths.xml]'s own doc — granting the whole cache root would let the chosen
 * viewer app browse every attachment this app has ever downloaded, not just this one bubble;
 * (2) a viewer resolves `ACTION_VIEW` largely off the file's extension, and an extension-less Uri
 * with a generic mimetype routinely fails to find a handler on a real device even when one exists.
 */
object FileOpening {
    /** `null` if the local copy itself fails (disk full, permission) — the caller shows an error
     * instead of silently doing nothing; `startActivity` on the returned [Intent] can still throw
     * `ActivityNotFoundException` separately (no viewer installed at all), which is the caller's
     * own `runCatching` to make, not this function's. */
    fun openFileIntent(context: Context, sourceFile: File, filename: String, mimeType: String?): Intent? {
        val safeName = sanitizeFilename(filename)
        val uri = copyToOpenDir(context, sourceFile, safeName) ?: return null
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, resolvedMimeType(mimeType, safeName))
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }

    /** Same copy-into-the-scoped-`open/`-subfolder-then-[FileProvider] mechanism as
     * [openFileIntent] (see that function's own doc on why: never hand out the whole cache root),
     * but builds an [Intent.ACTION_SEND] instead of [Intent.ACTION_VIEW] — the image viewer's
     * "forward" button (WhatsApp-parity restyle) needs the system share sheet, not a single fixed
     * viewer app. `null` for the exact same reason [openFileIntent] can be: the local copy itself
     * failed. */
    fun shareFileIntent(context: Context, sourceFile: File, filename: String, mimeType: String?): Intent? {
        val safeName = sanitizeFilename(filename)
        val uri = copyToOpenDir(context, sourceFile, safeName) ?: return null
        return Intent(Intent.ACTION_SEND).apply {
            type = resolvedMimeType(mimeType, safeName)
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }

    /** `null` if the copy itself fails (disk full, permission) — shared by [openFileIntent] and
     * [shareFileIntent] so both go through the exact same scoped-subfolder/[FileProvider] path
     * instead of two copies of this logic that could quietly drift apart. [safeName] is expected
     * already sanitized — both call sites need it sanitized themselves anyway, for
     * [resolvedMimeType]. */
    private fun copyToOpenDir(context: Context, sourceFile: File, safeName: String): Uri? {
        val openDir = File(context.cacheDir, "open").apply { mkdirs() }
        val target = File(openDir, safeName)
        runCatching { sourceFile.copyTo(target, overwrite = true) }.getOrElse { return null }
        return FileProvider.getUriForFile(context, "${context.packageName}.files", target)
    }

    /** [declared] falls back to [MimeTypeMap] off the file's own extension whenever it is missing
     * or the generic `application/octet-stream` the bridge sometimes sends (see [ChatMessage]'s
     * own doc on that being a known, verified-live gap) — `ACTION_VIEW` resolves a handler mostly
     * off this field, so a wrong/generic one here is the single most common reason "Apri con…"
     * comes back empty for a file that objectively has a viewer installed. */
    internal fun resolvedMimeType(declared: String?, filename: String): String {
        if (!declared.isNullOrBlank() && declared != GENERIC_MIME) return declared
        val extension = filename.substringAfterLast('.', missingDelimiterValue = "")
        val fromExtension = extension.takeIf { it.isNotEmpty() }
            ?.let { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it.lowercase()) }
        return fromExtension ?: declared ?: GENERIC_MIME
    }

    private const val GENERIC_MIME = "application/octet-stream"
}

/** The remote filename (`content.body`/`content.filename`) is attacker-controlled — a malicious
 * contact could send `"../../../etc/passwd"` or an absolute path. Strips any directory component
 * and `..` traversal before the name is ever used to build a real [File] path, independent of
 * [android.content.Context] so it is directly unit-testable. Never returns blank (a stripped-down
 * name with nothing left behind falls back to a generic one). */
internal fun sanitizeFilename(raw: String): String {
    val base = raw.substringAfterLast('/').substringAfterLast('\\')
    val cleaned = base.replace("..", "_").trim()
    return cleaned.ifBlank { "file" }
}
