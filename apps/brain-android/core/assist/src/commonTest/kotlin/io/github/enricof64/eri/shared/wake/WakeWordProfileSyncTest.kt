// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfileSync
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfileSync.Outcome
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordRemote
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordStore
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
    }

    private class Remote(var stored: WakeWordProfile? = null, var down: Boolean = false) : WakeWordRemote {
        var calls = 0
        override suspend fun get(): WakeWordProfile? { calls++; if (down) error("offline"); return stored }
        override suspend fun put(profile: WakeWordProfile) { calls++; if (down) error("offline"); stored = profile }
        override suspend fun delete() { calls++; if (down) error("offline"); stored = null }
    }

    private val prof = WakeWordProfile("Nova", 3.0, 0.05, "VERIFIED", 1L)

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
    }

    @Test fun anOfflineUploadIsRetriedOnTheNextPull() = runTest {
        val st = Store(); val r = Remote(down = true)
        val s = WakeWordProfileSync(st, r) { true }
        assertEquals(Outcome.OFFLINE, s.save(prof))
        assertTrue(st.pendingUpload)
        r.down = false
        assertEquals(Outcome.UPLOADED, s.pull())
        assertEquals(prof, r.stored)
        assertFalse(st.pendingUpload)
    }

    @Test fun aDeleteThatCouldNotReachTheServerIsRetriedBeforeAnyPull() = runTest {
        val st = Store(); val r = Remote()
        val s = WakeWordProfileSync(st, r) { true }
        s.save(prof)
        r.down = true
        assertEquals(Outcome.OFFLINE, s.delete())
        assertNull(st.p)
        assertTrue(st.pendingDelete)
        // still offline: the profile must not be pulled back
        assertEquals(Outcome.OFFLINE, s.pull())
        assertNull(st.p)
        r.down = false
        assertEquals(Outcome.NOTHING, s.pull())
        assertNull(r.stored)
        assertNull(st.p)
        assertFalse(st.pendingDelete)
    }

    @Test fun deletingAfterOptingOutStillRemovesTheServerCopy() = runTest {
        val r = Remote(); var on = true
        val s = WakeWordProfileSync(Store(), r) { on }
        s.save(prof)
        on = false
        s.delete()
        assertNull(r.stored)
    }

    @Test fun aFailedProfileFromTheServerIsNotAdopted() = runTest {
        val r = Remote(prof.copy(status = "FAILED")); val st = Store()
        assertEquals(Outcome.NOTHING, WakeWordProfileSync(st, r) { true }.pull())
        assertNull(st.p)
    }
}
