// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

/** What a caller (the upload queue, a screen) may do about a failure. */
enum class Retry {
    /** The same request will fail the same way: change something first. */
    NEVER,
    /** Reload the item and plan again (a stale revision, a changed path). */
    AFTER_REFRESH,
    /** A transient condition: send the same request again later. */
    LATER,
    /** Only a person can unblock it (quota, sign-in, a name). */
    PERSON,
}

/**
 * Every way a backend call fails. [code] is the server's stable code (or a client code: `network`, `timeout`, `unsupported`,
 * `decode`). The user text is `error.files.<code>` in `i18n/src` ([i18nKey]): the server's English message is for logs only.
 */
sealed class FilesError(val code: String, val retry: Retry, message: String, cause: Throwable? = null) : Exception(message, cause) {
    /** The text key; a code without a text falls back to `error.files.unknown`, so a raw key is never shown. */
    val i18nKey: String get() = if (code in TEXT_CODES) "error.files.$code" else "error.files.unknown"

    /** 412 `stale_revision`: the item moved on; [current] is what the server has now. */
    class Stale(val current: FileItem?, m: String = "") : FilesError("stale_revision", Retry.AFTER_REFRESH, m)
    /** 409 `item_mismatch`: another item stands at the path (`expected_item`). */
    class ItemMismatch(val current: FileItem?, m: String = "") : FilesError("item_mismatch", Retry.AFTER_REFRESH, m)
    class NameExists(m: String = "") : FilesError("name_exists", Retry.PERSON, m)
    class ParentMissing(m: String = "") : FilesError("parent_missing", Retry.AFTER_REFRESH, m)
    class Cycle(m: String = "") : FilesError("cycle", Retry.NEVER, m)
    class NotFound(m: String = "") : FilesError("not_found", Retry.AFTER_REFRESH, m)
    class InvalidName(m: String = "") : FilesError("invalid_name", Retry.PERSON, m)
    class BadRequest(code: String, m: String = "") : FilesError(code, Retry.NEVER, m)
    /** 409 `external_change`: the live file was changed outside ERI Files; nothing was written. */
    class ExternalChange(m: String = "") : FilesError("external_change", Retry.PERSON, m)
    /** 409 `op_id_reused`: the same operation id was sent with ANOTHER request. A client bug: never retry. */
    class OpIdReused(m: String = "") : FilesError("op_id_reused", Retry.NEVER, m)
    /** 428: deleting a non-empty folder needs `base_dir_rev`. */
    class DirRevRequired(m: String = "") : FilesError("dir_rev_required", Retry.AFTER_REFRESH, m)
    class Quota(val usedBytes: Long, val quotaBytes: Long, val incomingBytes: Long, m: String = "") : FilesError("quota", Retry.PERSON, m)
    class NoSpace(m: String = "") : FilesError("no_space", Retry.LATER, m)
    class TooLarge(m: String = "") : FilesError("too_large", Retry.NEVER, m)
    class SizeMismatch(m: String = "") : FilesError("size_mismatch", Retry.NEVER, m)
    class HashMismatch(m: String = "") : FilesError("hash_mismatch", Retry.NEVER, m)
    class Locked(m: String = "") : FilesError("locked", Retry.LATER, m)
    /** 409 `offset`: the server holds [offset] bytes of the upload: resume from there. */
    class OffsetMismatch(val offset: Long, m: String = "") : FilesError("offset", Retry.LATER, m)
    /** 410 `resync`: the cursor is too old or from another epoch. List again, then resume from [cursor]. */
    class Resync(val epoch: Long, val head: Long, val cursor: String, m: String = "") : FilesError("resync", Retry.AFTER_REFRESH, m)
    class Forbidden(m: String = "") : FilesError("forbidden", Retry.PERSON, m)
    class Unauthorized(m: String = "") : FilesError("unauthorized", Retry.PERSON, m)
    /** 415 `client_render`: a PDF; the client draws it from the content. Not a failure to show. */
    class ClientRender(m: String = "") : FilesError("client_render", Retry.NEVER, m)
    class Unsupported(m: String = "") : FilesError("unsupported", Retry.NEVER, m)
    class Busy(m: String = "") : FilesError("busy", Retry.LATER, m)
    class Server(val status: Int, m: String = "") : FilesError("internal", Retry.LATER, m)
    class Unreachable(m: String = "", cause: Throwable? = null) : FilesError("network", Retry.LATER, m, cause)
    class Timeout(m: String = "", cause: Throwable? = null) : FilesError("timeout", Retry.LATER, m, cause)
    class Decode(m: String = "", cause: Throwable? = null) : FilesError("decode", Retry.NEVER, m, cause)
    /** The copy on this device could not be made or kept (disk full, storage error, a short download): nothing usable was left behind. */
    class LocalCopy(m: String = "", cause: Throwable? = null) : FilesError("local_copy", Retry.LATER, m, cause)
    /** No app on this device opens this kind of file ("Open with"). */
    class NoApp(m: String = "", cause: Throwable? = null) : FilesError("no_app", Retry.NEVER, m, cause)
    /** The backend lacks [capability]: the UI should have hidden the action; this is the safety net. */
    class CapabilityMissing(val capability: Capability) : FilesError("capability_missing", Retry.NEVER, "backend lacks $capability")
    class Other(code: String, val status: Int, m: String = "") : FilesError(code, if (status >= 500) Retry.LATER else Retry.NEVER, m)

    companion object {
        /** The codes that have an `error.files.<code>` text in `i18n/src` (a test keeps this list and the catalog in step). */
        val TEXT_CODES: Set<String> = setOf(
            "stale_revision", "item_mismatch", "name_exists", "parent_missing", "cycle", "not_found", "invalid_name", "external_change",
            "op_id_reused", "dir_rev_required", "quota", "no_space", "too_large", "size_mismatch", "hash_mismatch", "locked", "offset",
            "resync", "forbidden", "unauthorized", "client_render", "unsupported", "busy", "internal", "network", "timeout", "decode",
            "capability_missing", "local_copy", "no_app",
            // public links (`/v1/share-links`): codes that only these routes have
            "lifetime_cap", "not_active", "changed", "blocked", "too_many_files", "bad_name", "scan_unavailable", "unscanned",
        )
        const val UNKNOWN_KEY = "error.files.unknown"

        /**
         * Map an HTTP failure to a [FilesError] from the status and the body (the `{"error": {...}}` envelope; a body that is not
         * one maps by status alone). Pure and golden-tested: this is the only place the server's codes are interpreted.
         */
        fun fromHttp(status: Int, body: String?): FilesError {
            val env = body?.takeIf { it.isNotBlank() }?.let { runCatching { FilesJson.decodeFromString(ErrorEnvelope.serializer(), it) }.getOrNull() }
            return from(status, env?.error ?: ErrorBody(), env)
        }

        /**
         * The ONE place the server's codes are interpreted. [fromHttp] calls it with the envelope of a failed response; the per-operation
         * results of a batch (`{ok:false, status, error:{...}}`) call it with the entry's own status and error and no envelope.
         */
        fun from(status: Int, e: ErrorBody, env: ErrorEnvelope? = null): FilesError {
            val code = e.code
            val m = e.message
            val cur = e.current
            fun item(): FileItem? = cur?.let { runCatching { FilesJson.decodeFromJsonElement(FileItem.serializer(), it) }.getOrNull() }
            return when (code) {
                "stale_revision" -> Stale(item(), m)
                "item_mismatch" -> ItemMismatch(item(), m)
                "name_exists" -> NameExists(m)
                "parent_missing" -> ParentMissing(m)
                "cycle" -> Cycle(m)
                "invalid_name" -> InvalidName(m)
                "external_change" -> ExternalChange(m)
                "op_id_reused" -> OpIdReused(m)
                "dir_rev_required" -> DirRevRequired(m)
                "quota" -> Quota(e.usedBytes ?: 0, e.quotaBytes ?: 0, e.incomingBytes ?: 0, m)
                "no_space" -> NoSpace(m)
                "too_large" -> TooLarge(m)
                "size_mismatch" -> SizeMismatch(m)
                "hash_mismatch" -> HashMismatch(m)
                "locked" -> Locked(m)
                "offset" -> OffsetMismatch(offsetOf(cur), m)
                "resync" -> Resync(env?.epoch ?: 0, env?.head ?: 0, env?.cursor.orEmpty(), m)
                "client_render" -> ClientRender(m)
                "busy", "upload_busy" -> Busy(m)
                "bad_cursor", "bad_request", "bad_date", "range" -> BadRequest(code, m)
                "forbidden" -> Forbidden(m)
                "not_found" -> NotFound(m)
                "unsupported" -> Unsupported(m)
                // share links: 503 `scan_unavailable` (try later) and 422 `unscanned` keep their own code, they are not a generic busy/other
                "scan_unavailable", "unscanned" -> Other(code, status, m)
                // the document editor: 415 `unsupported_type` (not a kind it opens) and 503 `editor_unavailable` (not a generic busy)
                "unsupported_type", "editor_unavailable" -> Other(code, status, m)
                else -> when {
                    status == 401 -> Unauthorized(m)
                    status == 403 -> Forbidden(m)
                    status == 404 -> NotFound(m)
                    status == 408 || status == 504 -> Timeout(m)
                    status == 429 || status == 503 -> Busy(m)
                    status >= 500 -> Server(status, m)
                    else -> Other(code.ifEmpty { "http_$status" }, status, m)
                }
            }
        }

        private fun offsetOf(cur: JsonObject?): Long = cur?.get("offset")?.jsonPrimitive?.let { it.longOrNull ?: it.contentOrNull?.toLongOrNull() } ?: 0L
    }
}
