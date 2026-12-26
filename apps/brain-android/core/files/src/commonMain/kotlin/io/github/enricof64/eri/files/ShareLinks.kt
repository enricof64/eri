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
 * default and at most 90 at creation, unless the installation says otherwise in `GET /v1/share-links/config` ([ShareConfig]); extending sets the expiry to now + n days (n up to that maximum) and never past the total life cap
 * (409 `lifetime_cap`, terminal); an ended link never comes back (409 `not_active`).
 */
object ShareRules {
    const val DEFAULT_DAYS = 7
    const val MIN_DAYS = 1
    /** The built-in range, used ONLY while the server's own is unknown (`GET /v1/share-links/config` answered 404 or failed): see [ShareConfig.FALLBACK]. */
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

/** The caller's own limits after the per-person overrides. `null` (or 0) = no limit. */
@Serializable
data class ShareLimits(
    @SerialName("max_bytes") val maxBytes: Long? = null,
    @SerialName("max_active") val maxActive: Long? = null,
    @SerialName("quota_bytes") val quotaBytes: Long? = null,
) {
    val hasMaxBytes: Boolean get() = (maxBytes ?: 0) > 0
    val hasMaxActive: Boolean get() = (maxActive ?: 0) > 0
    val hasQuota: Boolean get() = (quotaBytes ?: 0) > 0
}

/** What the caller already uses: active links and the bytes they hold. */
@Serializable
data class ShareUsage(val active: Long = 0, val bytes: Long = 0)

/**
 * `GET /v1/share-links/config`: what this server accepts, for any signed-in person. The client offers a day range and shows limits from
 * it instead of hard-coding them. [FALLBACK] is the built-in range for a server without the route (404) or an unreadable answer.
 */
@Serializable
data class ShareConfig(
    @SerialName("min_days") val minDays: Int = ShareRules.MIN_DAYS,
    @SerialName("default_days") val defaultDays: Int = ShareRules.DEFAULT_DAYS,
    @SerialName("max_days") val maxDays: Int = ShareRules.MAX_DAYS,
    val scan: Boolean = true,
    @SerialName("over_limit") val overLimit: String = "allow_unscanned",
    @SerialName("scan_max_bytes") val scanMaxBytes: Long? = null,
    val limits: ShareLimits = ShareLimits(),
    val usage: ShareUsage = ShareUsage(),
) {
    /** The same values, made consistent: min at least 1, max at least min, default inside the range. A server that sends nonsense never gives an empty slider. */
    fun sane(): ShareConfig {
        val lo = minDays.coerceAtLeast(1)
        val hi = maxDays.coerceAtLeast(lo)
        return copy(minDays = lo, maxDays = hi, defaultDays = defaultDays.coerceIn(lo, hi))
    }

    val range: IntRange get() = minDays..maxDays
    val blocksOverLimit: Boolean get() = overLimit == "block"

    companion object {
        val FALLBACK = ShareConfig(scan = true)
    }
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
    /** What the server accepts; [ShareConfig.FALLBACK] until [loadConfig] has an answer, and again when the route is missing. */
    var config: ShareConfig = ShareConfig.FALLBACK
        private set

    /**
     * Reads `GET /v1/share-links/config`. A server without the route (404, or a backend that does not know it) keeps the built-in
     * range; so does any other failure, because the creation itself is still checked by the server. Never throws but for cancellation.
     */
    suspend fun loadConfig(): ShareConfig {
        config = try {
            backend.shareConfig().sane()
        } catch (e: CancellationException) {
            throw e
        } catch (e: FilesError) {
            ShareConfig.FALLBACK
        }
        return config
    }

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
        problem(items, o, config)?.let { return Created.Invalid(it) }
        return try { Created.Done(backend.createShareLink(space, items, o)) } catch (e: CancellationException) { throw e } catch (e: FilesError) { Created.Failed(e) }
    }

    /** Sets the expiry to now + [days]. Never offered below [minExtendDays]: a shorter date would SHORTEN the link. */
    suspend fun extend(link: ShareLink, days: Int): Changed {
        if (days !in minExtendDays(link, nowSec())..config.maxDays) return Changed.Invalid(Why.DAYS)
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

        /** Whether an extension can be offered at all: the link is active and one more day still fits inside the longest life from now. */
        fun canExtend(link: ShareLink, nowSec: Long, maxDays: Int = ShareRules.MAX_DAYS): Boolean = link.isActive && link.expires > nowSec && minExtendDays(link, nowSec) <= maxDays

        fun problem(items: List<String>, o: ShareOptions, config: ShareConfig = ShareConfig.FALLBACK): Why? = when {
            items.isEmpty() -> Why.NO_ITEMS
            items.size > ShareRules.MAX_ITEMS -> Why.TOO_MANY_ITEMS
            o.days !in config.range -> Why.DAYS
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


// ---------------------------------------------------------------------------------------------- administrator settings

/** The values of one layer (`stored` aside) of `GET /v1/share-links/settings`: sizes in MB, `0` = no limit. */
@Serializable
data class ShareSettingValues(
    @SerialName("default_days") val defaultDays: Int = ShareRules.DEFAULT_DAYS,
    @SerialName("max_days") val maxDays: Int = ShareRules.MAX_DAYS,
    @SerialName("max_mb") val maxMb: Long = 0,
    @SerialName("max_active") val maxActive: Long = 0,
    @SerialName("quota_mb") val quotaMb: Long = 0,
    val scan: Boolean = true,
    @SerialName("over_limit") val overLimit: String = "allow_unscanned",
    @SerialName("scan_max_mb") val scanMaxMb: Long = 0,
)

/** The hard ceilings the server will not go past. */
@Serializable
data class ShareCeilings(
    @SerialName("max_days") val maxDays: Int = ShareRules.MAX_DAYS,
    @SerialName("max_mb") val maxMb: Long = 100_000_000,
    @SerialName("max_active") val maxActive: Long = 1_000_000,
    @SerialName("scan_max_mb") val scanMaxMb: Long = 0,
)

/** The administrator's view: what runs now ([effective]), what the server's environment says ([environment]) and the [ceilings]. */
@Serializable
data class ShareSettingsView(
    val effective: ShareSettingValues = ShareSettingValues(),
    val environment: ShareSettingValues = ShareSettingValues(),
    val ceilings: ShareCeilings = ShareCeilings(),
)

/** What the settings form holds. A size or count of null is "no limit". */
data class ShareSettingsForm(
    val defaultDays: Int,
    val maxDays: Int,
    val maxMb: Long? = null,
    val quotaMb: Long? = null,
    val maxActive: Long? = null,
    val overLimit: String = "allow_unscanned",
    val scan: Boolean = true,
) {
    companion object {
        fun of(v: ShareSettingValues) = ShareSettingsForm(
            v.defaultDays, v.maxDays, v.maxMb.takeIf { it > 0 }, v.quotaMb.takeIf { it > 0 }, v.maxActive.takeIf { it > 0 }, v.overLimit, v.scan,
        )
    }
}

/**
 * The settings screen's logic (administrator only; the server answers 403 to anybody else, which is how the client knows: there is no
 * "am I admin" flag to trust). Writes go through `PATCH /v1/share-links/settings` and carry only what changed.
 */
class ShareSettingsController(private val backend: FilesBackend) {
    sealed interface Loaded {
        data class Ready(val view: ShareSettingsView) : Loaded
        /** 403 (not the administrator), 404 (feature off) or a server without the route: the screen is not offered. */
        data object NotAvailable : Loaded
        data class Failed(val error: FilesError) : Loaded
    }

    sealed interface Saved {
        data class Done(val view: ShareSettingsView) : Saved
        data class Invalid(val why: Why) : Saved
        data class Failed(val error: FilesError) : Saved
    }

    enum class Why { DAYS, DEFAULT_ABOVE_MAX, SIZE, COUNT, OVER_LIMIT, SCAN_OFF }

    suspend fun load(): Loaded = try {
        Loaded.Ready(backend.shareSettings())
    } catch (e: CancellationException) {
        throw e
    } catch (e: FilesError) {
        if (e is FilesError.Forbidden || e is FilesError.NotFound || e is FilesError.Unsupported) Loaded.NotAvailable else Loaded.Failed(e)
    }

    /** Sends the difference between [from] (what runs now) and [form]. Nothing changed: no call, the same view. */
    suspend fun save(from: ShareSettingsView, form: ShareSettingsForm): Saved {
        problem(form, from)?.let { return Saved.Invalid(it) }
        val body = patch(from.effective, form)
        if (body.isEmpty()) return Saved.Done(from)
        return try {
            Saved.Done(backend.patchShareSettings(body))
        } catch (e: CancellationException) {
            throw e
        } catch (e: FilesError) {
            Saved.Failed(e)
        }
    }

    companion object {
        fun problem(f: ShareSettingsForm, v: ShareSettingsView): Why? = when {
            f.maxDays !in 1..v.ceilings.maxDays || f.defaultDays !in 1..v.ceilings.maxDays -> Why.DAYS
            f.defaultDays > f.maxDays -> Why.DEFAULT_ABOVE_MAX
            (f.maxMb ?: 0) !in 0..v.ceilings.maxMb || (f.quotaMb ?: 0) !in 0..v.ceilings.maxMb -> Why.SIZE
            (f.maxActive ?: 0) !in 0..v.ceilings.maxActive -> Why.COUNT
            f.overLimit != "allow_unscanned" && f.overLimit != "block" -> Why.OVER_LIMIT
            // the virus scan can be turned on here, never off: that stays a decision of the server's environment
            v.effective.scan && !f.scan -> Why.SCAN_OFF
            else -> null
        }

        /** The fields of [f] that differ from [now]; `scan` only when it is being switched on. A limit of "none" is sent as 0. */
        fun patch(now: ShareSettingValues, f: ShareSettingsForm): kotlinx.serialization.json.JsonObject = kotlinx.serialization.json.buildJsonObject {
            fun num(k: String, v: Number) = put(k, kotlinx.serialization.json.JsonPrimitive(v))
            if (f.defaultDays != now.defaultDays) num("default_days", f.defaultDays)
            if (f.maxDays != now.maxDays) num("max_days", f.maxDays)
            if ((f.maxMb ?: 0) != now.maxMb) num("max_mb", f.maxMb ?: 0)
            if ((f.quotaMb ?: 0) != now.quotaMb) num("quota_mb", f.quotaMb ?: 0)
            if ((f.maxActive ?: 0) != now.maxActive) num("max_active", f.maxActive ?: 0)
            if (f.overLimit != now.overLimit) put("over_limit", kotlinx.serialization.json.JsonPrimitive(f.overLimit))
            if (f.scan && !now.scan) put("scan", kotlinx.serialization.json.JsonPrimitive(true))
        }
    }
}
