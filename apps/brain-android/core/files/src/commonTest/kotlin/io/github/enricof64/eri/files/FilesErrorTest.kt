// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

class FilesErrorTest {
    private fun err(status: Int, body: String) = FilesError.fromHttp(status, body)
    private val item = """{"id":"z","name":"a.txt","is_dir":false,"size":1,"mtime":1,"content_rev":5,"place_rev":1,"etag":"5-b","hash":"b","parent":"p","index_policy":"index","dir_rev":null}"""

    @Test fun staleCarriesTheCurrentItem() {
        val e = assertIs<FilesError.Stale>(err(412, """{"error":{"code":"stale_revision","message":"m","current":$item}}"""))
        assertEquals(5L, e.current?.contentRev)
        assertEquals(Retry.AFTER_REFRESH, e.retry)
    }

    @Test fun itemMismatchCarriesTheItemThatIsThere() {
        assertIs<FilesError.ItemMismatch>(err(409, """{"error":{"code":"item_mismatch","message":"m","current":$item}}"""))
    }

    /** The quota numbers sit BESIDE the code, not under `current`. */
    @Test fun quotaNumbersAreBesideTheCode() {
        val e = assertIs<FilesError.Quota>(err(507, """{"error":{"code":"quota","message":"m","used_bytes":900,"quota_bytes":1000,"incoming_bytes":200}}"""))
        assertEquals(Triple(900L, 1000L, 200L), Triple(e.usedBytes, e.quotaBytes, e.incomingBytes))
        assertEquals(Retry.PERSON, e.retry)
    }

    /** `offset` is the odd one: its number is inside `current`, not an item. */
    @Test fun offsetMismatchCarriesTheRealOffset() {
        assertEquals(4096L, assertIs<FilesError.OffsetMismatch>(err(409, """{"error":{"code":"offset","message":"m","current":{"offset":4096}}}""")).offset)
    }

    @Test fun resyncCarriesEpochHeadAndCursorBesideTheError() {
        val e = assertIs<FilesError.Resync>(err(410, """{"error":{"code":"resync","message":"m"},"epoch":3,"head":77,"cursor":"3.77"}"""))
        assertEquals(Triple(3L, 77L, "3.77"), Triple(e.epoch, e.head, e.cursor))
    }

    @Test fun theOtherServerCodes() {
        assertIs<FilesError.NameExists>(err(409, """{"error":{"code":"name_exists"}}"""))
        assertIs<FilesError.ParentMissing>(err(409, """{"error":{"code":"parent_missing"}}"""))
        assertIs<FilesError.Cycle>(err(409, """{"error":{"code":"cycle"}}"""))
        assertIs<FilesError.ExternalChange>(err(409, """{"error":{"code":"external_change"}}"""))
        assertIs<FilesError.OpIdReused>(err(409, """{"error":{"code":"op_id_reused"}}"""))
        assertIs<FilesError.DirRevRequired>(err(428, """{"error":{"code":"dir_rev_required"}}"""))
        assertIs<FilesError.InvalidName>(err(400, """{"error":{"code":"invalid_name"}}"""))
        assertIs<FilesError.NoSpace>(err(507, """{"error":{"code":"no_space"}}"""))
        assertIs<FilesError.TooLarge>(err(413, """{"error":{"code":"too_large"}}"""))
        assertIs<FilesError.ClientRender>(err(415, """{"error":{"code":"client_render"}}"""))
        assertIs<FilesError.Unsupported>(err(415, """{"error":{"code":"unsupported"}}"""))
        assertIs<FilesError.Busy>(err(503, """{"error":{"code":"busy"}}"""))
        assertIs<FilesError.Locked>(err(409, """{"error":{"code":"locked"}}"""))
    }

    @Test fun aBodyThatIsNotTheEnvelopeMapsByStatus() {
        assertIs<FilesError.Unauthorized>(err(401, "<html>"))
        assertIs<FilesError.Forbidden>(err(403, ""))
        assertIs<FilesError.NotFound>(err(404, "nope"))
        assertIs<FilesError.Busy>(err(429, "slow down"))
        assertIs<FilesError.Timeout>(err(504, ""))
        assertIs<FilesError.Server>(err(502, "bad gateway"))
        assertEquals("http_418", assertIs<FilesError.Other>(err(418, "")).code)
    }

    @Test fun i18nKeyIsTheCodeUnderErrorFiles() {
        assertEquals("error.files.quota", FilesError.Quota(0, 0, 0).i18nKey)
        assertEquals("error.files.name_exists", FilesError.NameExists().i18nKey)
    }
}
