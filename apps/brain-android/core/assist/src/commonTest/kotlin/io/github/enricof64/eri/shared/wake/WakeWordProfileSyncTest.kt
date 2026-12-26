// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.wake.RemoteWake
import io.github.enricof64.eri.shared.assist.voice.wake.VersionConflict
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfileSync
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfileSync.Outcome
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordRemote
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordStore
import io.github.enricof64.eri.shared.net.WakeWordSpecWire
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WakeWordProfileSyncTest {
    private class Store : WakeWordStore {
        var p: WakeWordProfile? = null
        override fun load() = p
        override fun save(profile: WakeWordProfile) { p = profile }
        override fun clear() { p = null }
        override var pendingDelete = false
        override var pendingUpload = false
        override var everUploaded = false
        override var knownVersion = 0L
    }

    /** A fake server with the contract's version counter, `If-Match` and `since`. */
    private class Remote : WakeWordRemote {
        var wake: WakeWordProfile? = null
        var version = 0L
        var down = false
        var calls = 0
        var lastIfMatch: Long? = null
        private fun gate() { calls++; if (down) error("offline") }
        override suspend fun fetch(since: Long?): RemoteWake {
            gate()
            if (wake == null) return RemoteWake.None(version)
            if (since != null && since >= version) return RemoteWake.NotModified(version)
            return RemoteWake.Doc(version, wake)
        }
        override suspend fun put(profile: WakeWordProfile, ifMatch: Long?): Long {
            gate(); lastIfMatch = ifMatch
            if (ifMatch != null && ifMatch != version) throw VersionConflict()
            wake = profile; return ++version
        }
        override suspend fun clear(ifMatch: Long?): Long {
            gate()
            if (ifMatch != null && ifMatch != version) throw VersionConflict()
            if (wake != null) { wake = null; version++ }
            return version
        }
        override suspend fun spec(): WakeWordSpecWire? = null
    }

    private val prof = WakeWordProfile("Nova", 3.0, 0.05, "VERIFIED", 100L)

    @Test fun withoutOptInNothingLeavesThePhone() = runTest {
        val st = Store(); val r = Remote()
        val s = WakeWordProfileSync(st, r) { false }
        assertEquals(Outcome.LOCAL_ONLY, s.save(prof))
        assertEquals(prof, st.p)
        assertEquals(Outcome.LOCAL_ONLY, s.pull())
        assertEquals(Outcome.NOTHING, s.delete())
        assertNull(st.p)
        assertEquals(0, r.calls)
    }

    @Test fun withOptInTheProfileGoesToTheServerAndComesBackOnAnotherDevice() = runTest {
        val r = Remote()
        val a = WakeWordProfileSync(Store(), r) { true }
        assertEquals(Outcome.UPLOADED, a.save(prof))
        val other = Store()
        assertEquals(Outcome.DOWNLOADED, WakeWordProfileSync(other, r) { true }.pull())
        assertEquals(prof, other.p)
        assertEquals(r.version, other.knownVersion)
    }

    @Test fun pollingWithSinceCostsNothingWhenTheVersionHasNotMoved() = runTest {
        val r = Remote(); val st = Store()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)
        assertEquals(Outcome.NOTHING, s.pull())
        assertEquals(prof, st.p)
    }

    @Test fun anOfflineUploadIsRetriedOnTheNextPull() = runTest {
        val st = Store(); val r = Remote(); r.down = true
        val s = WakeWordProfileSync(st, r) { true }
        assertEquals(Outcome.OFFLINE, s.save(prof))
        assertTrue(st.pendingUpload)
        r.down = false
        assertEquals(Outcome.UPLOADED, s.pull())
        assertEquals(prof, r.wake)
        assertFalse(st.pendingUpload)
    }

    @Test fun aWriteSendsTheVersionItIsBasedOn() = runTest {
        val r = Remote(); val st = Store()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)
        s.save(prof.copy(enrolledAt = 200L))
        assertEquals(1L, r.lastIfMatch)
    }

    @Test fun aNewerEnrolmentElsewhereWinsAConflict() = runTest {
        val r = Remote(); val st = Store()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)                                   // we know version 1
        r.wake = prof.copy(name = "Nova", boost = 2.0, enrolledAt = 500L); r.version = 2 // another device wrote
        assertEquals(Outcome.DOWNLOADED, s.save(prof.copy(enrolledAt = 300L)))
        assertEquals(500L, st.p!!.enrolledAt)
    }

    @Test fun ourNewerEnrolmentIsResentOnTheFreshVersion() = runTest {
        val r = Remote(); val st = Store()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)
        r.wake = prof.copy(enrolledAt = 50L); r.version = 2
        assertEquals(Outcome.UPLOADED, s.save(prof.copy(enrolledAt = 300L)))
        assertEquals(300L, r.wake!!.enrolledAt)
        assertEquals(3L, st.knownVersion)
    }

    @Test fun aDeleteThatCouldNotReachTheServerIsRetriedBeforeAnyPull() = runTest {
        val st = Store(); val r = Remote()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)
        r.down = true
        assertEquals(Outcome.OFFLINE, s.delete())
        assertNull(st.p)
        assertTrue(st.pendingDelete)
        assertEquals(Outcome.OFFLINE, s.pull())
        assertNull(st.p)
        r.down = false
        assertEquals(Outcome.NOTHING, s.pull())
        assertNull(r.wake)
        assertNull(st.p)
        assertFalse(st.pendingDelete)
    }

    @Test fun deletingAfterOptingOutStillRemovesTheServerCopy() = runTest {
        val r = Remote(); var on = true
        val s = WakeWordProfileSync(Store(), r) { on }
        s.save(prof)
        on = false
        s.delete()
        assertNull(r.wake)
    }

    @Test fun aDeleteOnAnotherDeviceRemovesTheLocalCopyAtThePull() = runTest {
        val r = Remote(); val a = Store(); val b = Store()
        val sa = WakeWordProfileSync(a, r) { true }; val sb = WakeWordProfileSync(b, r) { true }
        sa.save(prof); sb.pull()
        assertEquals(prof, b.p)
        sa.delete()                                    // version moves past b's
        assertEquals(Outcome.REMOVED, sb.pull())
        assertNull(b.p)
    }

    @Test fun anEraseThatResetTheServersCounterStillRemovesTheLocalCopy() = runTest {
        val r = Remote(); val b = Store()
        val sa = WakeWordProfileSync(Store(), r) { true }; val sb = WakeWordProfileSync(b, r) { true }
        sa.save(prof); sa.save(prof.copy(boost = 2.0)); sb.pull()                  // b knows version 2
        r.wake = null; r.version = 0                                               // the server's data was erased, counter back to 0
        assertEquals(Outcome.REMOVED, sb.pull())
        assertNull(b.p)
    }
}
