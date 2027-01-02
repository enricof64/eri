// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import java.net.URLDecoder
import java.net.URLEncoder

/**
 * The document id the system Files app and other apps hold on to: `v1:<profile>:<space>:<item>`, each part percent-encoded.
 * An item id is the server's UID, so an id survives a rename and a move; it is NEVER a path or a name. An empty item is the root folder of the space.
 * Pure on purpose (JVM-tested): [decode] answers null for anything that is not ours, and the provider turns that into "not found".
 */
internal data class DocRef(val profile: String, val space: String, val item: String) {
    val isRoot: Boolean get() = item.isEmpty()
}

internal object DocId {
    private const val VERSION = "v1"

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
    private fun dec(s: String): String? = try { URLDecoder.decode(s, "UTF-8") } catch (e: IllegalArgumentException) { null }

    fun encode(profile: String, space: String, item: String = ""): String = "$VERSION:${enc(profile)}:${enc(space)}:${enc(item)}"

    fun encode(ref: DocRef): String = encode(ref.profile, ref.space, ref.item)

    /** The id of the space's root folder, which is also the root id's document. */
    fun rootOf(profile: String, space: String): String = encode(profile, space, "")

    /** The id of a root of the roots list: one per space and profile (`v1:<profile>:<space>`). */
    fun rootId(profile: String, space: String): String = "$VERSION:${enc(profile)}:${enc(space)}"

    fun decode(id: String?): DocRef? {
        if (id.isNullOrEmpty()) return null
        val parts = id.split(':')
        if (parts.size != 4 || parts[0] != VERSION) return null
        val profile = dec(parts[1])?.takeIf { it.isNotEmpty() } ?: return null
        val space = dec(parts[2])?.takeIf { it.isNotEmpty() } ?: return null
        val item = dec(parts[3]) ?: return null
        return DocRef(profile, space, item)
    }

    /** The profile and space of a roots-list id, or null. */
    fun decodeRoot(rootId: String?): Pair<String, String>? {
        if (rootId.isNullOrEmpty()) return null
        val parts = rootId.split(':')
        if (parts.size != 3 || parts[0] != VERSION) return null
        val p = dec(parts[1])?.takeIf { it.isNotEmpty() } ?: return null
        val s = dec(parts[2])?.takeIf { it.isNotEmpty() } ?: return null
        return p to s
    }

    /** A short, non-reversible tag of an id for the logs: never the id itself, never a name or a path. */
    fun logTag(id: String?): String {
        val h = java.security.MessageDigest.getInstance("SHA-256").digest((id ?: "").toByteArray(Charsets.UTF_8))
        return h.take(4).joinToString("") { "%02x".format(it) }
    }
}
