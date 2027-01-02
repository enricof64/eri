// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.filesui.resources.*
import org.jetbrains.compose.resources.StringResource

/** The text of a [FilesError]: `error.files.<code>` of i18n/src, as a Compose string. A code without a text is the generic one, never a raw key. */
fun errorTextResource(e: FilesError): StringResource = when (e.i18nKey.removePrefix("error.files.")) {
    "stale_revision" -> Res.string.error_files_stale_revision
    "item_mismatch" -> Res.string.error_files_item_mismatch
    "name_exists" -> Res.string.error_files_name_exists
    "parent_missing" -> Res.string.error_files_parent_missing
    "cycle" -> Res.string.error_files_cycle
    "not_found" -> Res.string.error_files_not_found
    "invalid_name" -> Res.string.error_files_invalid_name
    "external_change" -> Res.string.error_files_external_change
    "op_id_reused" -> Res.string.error_files_op_id_reused
    "dir_rev_required" -> Res.string.error_files_dir_rev_required
    "quota" -> Res.string.error_files_quota
    "no_space" -> Res.string.error_files_no_space
    "too_large" -> Res.string.error_files_too_large
    "size_mismatch" -> Res.string.error_files_size_mismatch
    "hash_mismatch" -> Res.string.error_files_hash_mismatch
    "locked" -> Res.string.error_files_locked
    "offset" -> Res.string.error_files_offset
    "resync" -> Res.string.error_files_resync
    "forbidden" -> Res.string.error_files_forbidden
    "unauthorized" -> Res.string.error_files_unauthorized
    "client_render" -> Res.string.error_files_client_render
    "unsupported" -> Res.string.error_files_unsupported
    "busy" -> Res.string.error_files_busy
    "internal" -> Res.string.error_files_internal
    "network" -> Res.string.error_files_network
    "timeout" -> Res.string.error_files_timeout
    "decode" -> Res.string.error_files_decode
    "capability_missing" -> Res.string.error_files_capability_missing
    "local_copy" -> Res.string.error_files_local_copy
    "no_app" -> Res.string.error_files_no_app
    "lifetime_cap" -> Res.string.error_files_lifetime_cap
    "not_active" -> Res.string.error_files_not_active
    "changed" -> Res.string.error_files_changed
    "blocked" -> Res.string.error_files_blocked
    "scan_unavailable" -> Res.string.error_files_scan_unavailable
    "unscanned" -> Res.string.error_files_unscanned
    "too_many_files" -> Res.string.error_files_too_many_files
    "bad_name" -> Res.string.error_files_bad_name
    "unknown" -> Res.string.error_files_unknown
    else -> Res.string.error_files_unknown
}

/**
 * The reason alone, for a message that goes on to say "it will try again by itself": the same text as [errorTextResource] without the
 * "try again later" it may end with (the two sentences would contradict each other).
 */
fun retryReasonResource(code: String): StringResource = when (code) {
    "no_space" -> Res.string.reason_no_space
    "busy" -> Res.string.reason_busy
    "internal" -> Res.string.reason_internal
    else -> errorTextResource(FilesError.Other(code, 0))
}
