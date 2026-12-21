// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Keeps `FilesError` and the catalog in step: a code the app can produce never shows a raw key. */
class FilesTextsTest {
    private fun catalog(lang: String): Set<String> {
        val f = File("../../../../i18n/src/$lang/errors.json")
        assertTrue(f.isFile, "expected ${f.absolutePath}")
        return Regex("\"(error\\.files\\.[a-z_]+)\"\\s*:").findAll(f.readText()).map { it.groupValues[1] }.toSet()
    }

    private val serverCodes = listOf(
        "stale_revision", "item_mismatch", "name_exists", "parent_missing", "cycle", "invalid_name", "external_change", "op_id_reused",
        "dir_rev_required", "quota", "no_space", "too_large", "size_mismatch", "hash_mismatch", "locked", "offset", "resync",
        "client_render", "busy", "bad_cursor", "bad_request", "bad_date", "range", "forbidden", "not_found", "unsupported", "internal",
        "undecodable", "aborted", "never_heard_of_it",
    )

    @Test fun everyCodeResolvesToAKeyThatExistsInBothLanguages() {
        val en = catalog("en"); val itc = catalog("it")
        val errors = serverCodes.map { FilesError.fromHttp(400, """{"error":{"code":"$it"}}""") } +
            listOf(FilesError.Unreachable(), FilesError.Timeout(), FilesError.Decode(), FilesError.Unauthorized(), FilesError.Server(500),
                FilesError.CapabilityMissing(Capability.WRITE), FilesError.fromHttp(418, ""))
        for (e in errors) {
            assertTrue(e.i18nKey in en, "${e.code} -> ${e.i18nKey} missing in en")
            assertTrue(e.i18nKey in itc, "${e.code} -> ${e.i18nKey} missing in it")
        }
        assertEquals(UNKNOWN, FilesError.fromHttp(400, """{"error":{"code":"undecodable"}}""").i18nKey)
    }

    @Test fun everyTextCodeHasEntriesAndNothingIsOrphaned() {
        val keys = FilesError.TEXT_CODES.map { "error.files.$it" }.toSet() + UNKNOWN
        assertEquals(keys, catalog("en"))
        assertEquals(keys, catalog("it"))
    }

    private companion object { const val UNKNOWN = FilesError.UNKNOWN_KEY }
}
