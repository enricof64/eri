// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.provider.DocumentsContract
import android.webkit.MimeTypeMap

/** Name to MIME type for the system's lists. The lookup is injectable: the JVM has no extension table. */
internal object ProviderMime {
    const val FALLBACK = "application/octet-stream"

    private val system: (String) -> String? = { ext -> MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) }

    fun of(name: String, isDir: Boolean, lookup: (String) -> String? = system): String {
        if (isDir) return DocumentsContract.Document.MIME_TYPE_DIR
        val ext = name.substringAfterLast('.', "").lowercase()
        if (ext.isEmpty()) return FALLBACK
        return lookup(ext)?.takeIf { it.isNotBlank() } ?: FALLBACK
    }

    /** `.txt` for `text/plain` when [name] has no extension: a "Save as" names the file without one. */
    fun withExtension(name: String, mime: String, extensionOf: (String) -> String? = { MimeTypeMap.getSingleton().getExtensionFromMimeType(it) }): String {
        if (name.substringAfterLast('.', "").isNotEmpty() || mime == FALLBACK || mime == DocumentsContract.Document.MIME_TYPE_DIR) return name
        val ext = extensionOf(mime)?.takeIf { it.isNotBlank() } ?: return name
        return "$name.$ext"
    }
}
