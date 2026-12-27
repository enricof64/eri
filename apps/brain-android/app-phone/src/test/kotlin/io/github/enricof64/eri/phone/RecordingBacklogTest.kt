// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.RecordingBacklog
import io.github.enricof64.eri.phone.domain.RecordingBacklog.Action
import io.github.enricof64.eri.phone.domain.RecordingBacklog.FileInfo
import io.github.enricof64.eri.phone.domain.RecordingMeta
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class RecordingBacklogTest {
    private val now = 1_800_000_000_000L
    private val hour = 60L * 60 * 1000
    private val big = 200_000L

    private fun d(age: Long, size: Long = big, meta: Boolean = true, busy: Long? = null) =
        RecordingBacklog.decide(now - age, size, meta, now, busy)

    @Test fun aRecentFileWithDetailsIsRetried() = assertEquals(Action.RETRY, d(hour))

    @Test fun aFileStillSettlingIsLeftAlone() = assertEquals(Action.KEEP, d(30_000))

    @Test fun anOldFileIsDeletedWhateverItsSize() {
        assertEquals(Action.DELETE, d(RecordingBacklog.MAX_AGE_MS + 1))
        assertEquals(Action.DELETE, d(RecordingBacklog.MAX_AGE_MS + 1, meta = false))
    }

    @Test fun aTooShortFileIsDeleted() = assertEquals(Action.DELETE, d(hour, size = RecordingBacklog.MIN_BYTES - 1))

    @Test fun aFileWithoutDetailsIsNotGuessedAt() = assertEquals(Action.KEEP, d(hour, meta = false))

    @Test fun theRecordingInProgressIsNeverTouched() {
        assertEquals(Action.KEEP, d(RecordingBacklog.MAX_AGE_MS + 1, busy = now - RecordingBacklog.MAX_AGE_MS - 1))
    }

    @Test fun planCoversAFolder() {
        val t1 = now - hour; val t2 = now - 2 * hour; val t3 = now - 10 * 24 * hour; val t4 = now - 3 * hour
        val files = listOf(
            FileInfo("rec-$t1.aac", big), FileInfo("rec-$t1.meta", 40),
            FileInfo("rec-$t2.aac", 100), FileInfo("rec-$t2.meta", 40),
            FileInfo("rec-$t3.aac", big),
            FileInfo("rec-$t4.meta", 40), // its audio is gone
            FileInfo("notes.txt", 5),
        )
        val by = RecordingBacklog.plan(files, now, null).associate { it.name to it.action }
        assertEquals(Action.RETRY, by["rec-$t1.aac"])
        assertNull(by["rec-$t1.meta"])
        assertEquals(Action.DELETE, by["rec-$t2.aac"])
        assertEquals(Action.DELETE, by["rec-$t3.aac"])
        assertEquals(Action.DELETE, by["rec-$t4.meta"])
        assertNull(by["notes.txt"])
    }

    @Test fun metaRoundTrips() {
        val m = RecordingMeta("+00 555 0100", outgoing = true, durationMs = 12_345)
        assertEquals(m, RecordingMeta.decode(m.encode()))
        val v = RecordingMeta("com.example.voip", outgoing = false, durationMs = 9_000, voipPackage = "com.example.voip")
        assertEquals(v, RecordingMeta.decode(v.encode()))
        assertNull(RecordingMeta.decode("garbage"))
    }
}
