// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Public links ("Share with link"): a snapshot of some files behind a password and an expiry, opened by people outside on the
 * public gateway. Routes: `/v1/share-links` of the Files server (docs/dev/eri-files-share-links.md, section 5.2). The server's
 * code is the contract where it differs from the page: `url_path` is `/files/<id>` and the scan state is `scan`.
 *
 * Rules the screens rely on (all enforced by the server; the client only avoids sending what it knows will fail):
 * only a person who MANAGES the space creates (403 for editors and readers, 404 for a person who sees one folder); 7 days by
 * default and at most 90 at creation (the installation may set it lower: the server answers 400 then); extending sets the expiry to now + n days (n up to 90) and never past the total life cap
 * (409 `lifetime_cap`, terminal); an ended link never comes back (409 `not_active`).
 */
object ShareRules {
    const val DEFAULT_DAYS = 7
    const val MIN_DAYS = 1
    const val MAX_DAYS = 90
    const val MIN_PASSWORD = 12
    const val MAX_NOTE = 500
    const val MAX_ITEMS = 50
    const val DAY_SEC = 86_400L

    const val STATE_ACTIVE = "active"
    const val STATE_EXPIRED = "expired"
    const val STATE_REVOKED = "revoked"

    const val SCAN_CLEAN = "clean"
    const val SCAN_UNSCANNED = "unscanned"
}

/** One link of the owner's list (`GET /v1/share-links`). [password] is set only on the answer of a regeneration. */
@Serializable
data class ShareLink(
    val id: String,
    val producer: String = "files",
    val title: String = "",
    val state: String = ShareRules.STATE_ACTIVE,
    val created: Long = 0,
    val expires: Long = 0,
    val bytes: Long = 0,
    val entries: Int = 0,
    @SerialName("max_downloads") val maxDownloads: Int? = null,
    val mode: String = "download",
    /** `clean` or `unscanned`: a link with at least one file that did not go through the virus scan, either because it is above what the scanner takes (the default, `ERI_FILES_SHARE_SCAN_OVER_LIMIT=allow_unscanned`; with `block` the server answers 422 `unscanned`) or because the scan is off (`ERI_FILES_SHARE_SCAN=0`). A scanner that is down is never `unscanned`: 503 `scan_unavailable`. Older answers have none: treated as unknown. */
    val scan: String = "",
    /** The NAME of the space the link came from. */
    val space: String? = null,
    val downloads: Long = 0,
    @SerialName("last_access") val lastAccess: Long? = null,
    @SerialName("failed_attempts") val failedAttempts: Long = 0,
    val password: String? = null,
    /** The public address, when the server knows its gateway (`ERI_FILES_SHARE_PUBLIC_URL`); otherwise the profile or the person says it. */
    val url: String? = null,
    @SerialName("share_base") val shareBase: String? = null,
    /** The creator's subject, and whether that is the caller. Older servers send neither: [mine] is then null. */
    val owner: String? = null,
    val mine: Boolean? = null,
) {
    val isActive: Boolean get() = state == ShareRules.STATE_ACTIVE
    val unscanned: Boolean get() = scan == ShareRules.SCAN_UNSCANNED

    /** The path of the link on the public host (`/files/<id>`): the producer prefix is part of the address. */
    val urlPath: String get() = "/$producer/$id"

    /** Whole days left, rounded up; 0 when over. */
    fun daysLeft(nowSec: Long): Int = if (expires <= nowSec) 0 else ((expires - nowSec + ShareRules.DAY_SEC - 1) / ShareRules.DAY_SEC).toInt()
}

@Serializable
data class ShareLinksResponse(val shares: List<ShareLink> = emptyList())

/** The answer of `POST /v1/share-links` (201). [password] comes only when the server generated it, and only here: it is never shown again. */
@Serializable
data class CreatedShare(
    val id: String,
    @SerialName("url_path") val urlPath: String,
    val title: String = "",
    val expires: Long = 0,
    val entries: Int = 0,
    val bytes: Long = 0,
    val scan: String = "",
    val password: String? = null,
    val url: String? = null,
    @SerialName("share_base") val shareBase: String? = null,
) {
    val unscanned: Boolean get() = scan == ShareRules.SCAN_UNSCANNED
}

/** What a person chooses when creating. A null [password] has the server generate one (shown once). */
data class ShareOptions(
    val days: Int = ShareRules.DEFAULT_DAYS,
    val password: String? = null,
    val note: String = "",
    val viewOnly: Boolean = false,
    val title: String = "",
)

/** The address people outside open: the public base of the gateway plus the producer path. Pure. */
object ShareUrl {
    /** The address to show: what the server built (`url`), else its `share_base`, else the app's own [base]. Pure. */
    fun pick(url: String?, shareBase: String?, base: String?, urlPath: String): String? {
        val u = url?.trim().orEmpty()
        if (u.startsWith("https://") || u.startsWith("http://")) return u
        return build(clean(shareBase) ?: base, urlPath)
    }

    /** `https://share.example` + `/files/<id>`; null when no valid public base is known (the screen then cannot copy a link). */
    fun build(base: String?, urlPath: String): String? {
        val b = clean(base) ?: return null
        return b + "/" + urlPath.trimStart('/')
    }

    /** A public base has a scheme and a host, never a path, query or secret in it. Anything else is null. */
    fun clean(raw: String?): String? {
        val s = raw?.trim()?.trimEnd('/').orEmpty()
        if (s.isEmpty()) return null
        val scheme = s.substringBefore("://", "")
        if (scheme != "https" && scheme != "http") return null
        val rest = s.substringAfter("://")
        if (rest.isEmpty() || rest.any { it == '/' || it == '?' || it == '#' || it == '@' || it.isWhitespace() }) return null
        return "$scheme://$rest"
    }

    /**
     * The public base when the profile does not state one: the Files host `files.<domain>` is paired with `share.<domain>` (the
     * one public host of the gateway). Any other shape of address is not guessed: null.
     */
    fun derive(filesBase: String?): String? {
        val b = clean(filesBase) ?: return null
        val scheme = b.substringBefore("://")
        val host = b.substringAfter("://")
        if (!host.startsWith("files.")) return null
        return "$scheme://share." + host.removePrefix("files.")
    }
}

/**
 * Create, list, extend, regenerate the password of and revoke public links. Every method returns an outcome; nothing throws except
 * cancellation. Texts are the screens' (the `FilesError.code` says which).
 */
class ShareLinksController(private val backend: FilesBackend, private val nowSec: () -> Long) {
    sealed interface Listing {
        data class Ready(val links: List<ShareLink>) : Listing
        data class Failed(val error: FilesError) : Listing
    }

    sealed interface Created {
        data class Done(val share: CreatedShare) : Created
        data class Invalid(val why: Why) : Created
        data class Failed(val error: FilesError) : Created
    }

    sealed interface Changed {
        data class Done(val link: ShareLink) : Changed
        /** 409 `lifetime_cap`: the link has the longest life it can have. Terminal: create a new one. */
        data object LifetimeCap : Changed
        /** 409 `not_active` (or the link is gone, 404): nothing to change any more. */
        data object Ended : Changed
        data class Invalid(val why: Why) : Changed
        data class Failed(val error: FilesError) : Changed
    }

    enum class Why { NO_ITEMS, TOO_MANY_ITEMS, DAYS, PASSWORD_SHORT, NOTE_LONG }

    suspend fun list(): Listing = try { Listing.Ready(backend.shareLinks()) } catch (e: CancellationException) { throw e } catch (e: FilesError) { Listing.Failed(e) }

    /** [items] are item ids of [space]; the server needs `manage` on the space (403 otherwise) and reads every item. */
    suspend fun create(space: String, items: List<String>, o: ShareOptions): Created {
        problem(items, o)?.let { return Created.Invalid(it) }
        return try { Created.Done(backend.createShareLink(space, items, o)) } catch (e: CancellationException) { throw e } catch (e: FilesError) { Created.Failed(e) }
    }

    /** Sets the expiry to now + [days]. Never offered below [minExtendDays]: a shorter date would SHORTEN the link. */
    suspend fun extend(link: ShareLink, days: Int): Changed {
        if (days !in minExtendDays(link, nowSec())..ShareRules.MAX_DAYS) return Changed.Invalid(Why.DAYS)
        return change { backend.updateShareLink(link.id, days = days) }
    }

    /** A new generated password; ends every open session. The new password is in [ShareLink.password] of the result, once. */
    suspend fun regeneratePassword(link: ShareLink): Changed = change { backend.updateShareLink(link.id, regeneratePassword = true) }

    suspend fun revoke(link: ShareLink): Changed = change { backend.revokeShareLink(link.id) }

    private suspend fun change(call: suspend () -> ShareLink): Changed = try {
        Changed.Done(call())
    } catch (e: CancellationException) {
        throw e
    } catch (e: FilesError) {
        when {
            e.code == "lifetime_cap" -> Changed.LifetimeCap
            e.code == "not_active" || e is FilesError.NotFound -> Changed.Ended
            else -> Changed.Failed(e)
        }
    }

    companion object {
        /**
         * The smallest "days from now" that does not shorten the link: the days it still has, plus one. Above [ShareRules.MAX_DAYS]
         * there is nothing to offer (the link is at the edge of what one extension can reach).
         */
        fun minExtendDays(link: ShareLink, nowSec: Long): Int = (link.daysLeft(nowSec) + 1).coerceAtLeast(ShareRules.MIN_DAYS)

        /** Whether an extension can be offered at all: the link is active and one more day still fits inside 30 days from now. */
        fun canExtend(link: ShareLink, nowSec: Long): Boolean = link.isActive && link.expires > nowSec && minExtendDays(link, nowSec) <= ShareRules.MAX_DAYS

        fun problem(items: List<String>, o: ShareOptions): Why? = when {
            items.isEmpty() -> Why.NO_ITEMS
            items.size > ShareRules.MAX_ITEMS -> Why.TOO_MANY_ITEMS
            o.days !in ShareRules.MIN_DAYS..ShareRules.MAX_DAYS -> Why.DAYS
            o.password != null && o.password.length < ShareRules.MIN_PASSWORD -> Why.PASSWORD_SHORT
            o.note.length > ShareRules.MAX_NOTE -> Why.NOTE_LONG
            else -> null
        }
    }
}

/** The bodies of the public-link routes. A field that has no value is left out, never sent as `null` (the server reads `null` password as "generate"). */
object ShareWire {
    fun create(space: String, items: List<String>, o: ShareOptions): kotlinx.serialization.json.JsonObject = kotlinx.serialization.json.buildJsonObject {
        put("space", kotlinx.serialization.json.JsonPrimitive(space))
        put("items", kotlinx.serialization.json.JsonArray(items.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        put("days", kotlinx.serialization.json.JsonPrimitive(o.days))
        o.password?.let { put("password", kotlinx.serialization.json.JsonPrimitive(it)) }
        if (o.note.isNotEmpty()) put("note", kotlinx.serialization.json.JsonPrimitive(o.note))
        if (o.title.isNotBlank()) put("title", kotlinx.serialization.json.JsonPrimitive(o.title.trim()))
        put("mode", kotlinx.serialization.json.JsonPrimitive(if (o.viewOnly) "view" else "download"))
    }

    fun update(days: Int?, regeneratePassword: Boolean): kotlinx.serialization.json.JsonObject = kotlinx.serialization.json.buildJsonObject {
        days?.let { put("days", kotlinx.serialization.json.JsonPrimitive(it)) }
        if (regeneratePassword) put("regenerate_password", kotlinx.serialization.json.JsonPrimitive(true))
    }
}
