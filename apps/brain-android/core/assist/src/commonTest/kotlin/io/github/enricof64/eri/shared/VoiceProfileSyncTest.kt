// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCentroid
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfileMerge
import io.github.enricof64.eri.shared.assist.voice.speaker.SyncOutcome
import io.github.enricof64.eri.shared.assist.voice.speaker.VoiceProfileRemote
import io.github.enricof64.eri.shared.assist.voice.speaker.VoiceProfileSync
import io.github.enricof64.eri.shared.assist.voice.speaker.toProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.toWire
import io.github.enricof64.eri.shared.net.VoiceProfileWire
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class VoiceProfileSyncTest {
    private fun c(lang: String, cond: String, t: Long, v: Float = 1f) = SpeakerCentroid(lang, cond, List(4) { v }, t)
    private fun p(vararg cs: SpeakerCentroid, model: String = "m1", user: String = "alice", consent: Long = 10) =
        SpeakerProfile(user, model, consent, cs.toList())

    private class Fake(var stored: VoiceProfileWire? = null, var down: Boolean = false) : VoiceProfileRemote {
        var deleted = 0
        override suspend fun get() = if (down) error("offline") else stored
        override suspend fun put(profile: VoiceProfileWire, replace: Boolean): VoiceProfileWire {
            if (down) error("offline")
            val merged = if (replace || stored == null) profile
            else SpeakerProfileMerge.merge(stored!!.toProfile("x"), profile.toProfile("x")).toWire()
            stored = merged
            return merged
        }
        override suspend fun delete() { if (down) error("offline"); deleted++; stored = null }
    }

    @Test fun mergeKeepsBothLanguagesAndNewestPerLanguage() {
        val a = p(c("it", "normal", 100, 1f), c("it", "loud", 110, 1f))
        val b = p(c("fr", "normal", 200, 3f), c("it", "normal", 300, 2f))
        val m = SpeakerProfileMerge.merge(a, b)
        assertEquals(setOf("it" to "normal", "fr" to "normal"), m.centroids.map { it.lang to it.condition }.toSet())
        assertEquals(2f, m.centroids.first { it.lang == "it" }.vector[0])
    }

    @Test fun mergeStaleSideDoesNotOverwriteNewer() {
        val newer = p(c("it", "normal", 300, 2f))
        val stale = p(c("it", "normal", 50, 9f))
        assertEquals(2f, SpeakerProfileMerge.merge(newer, stale).centroids.single().vector[0])
    }

    @Test fun mergeOfDifferentModelsTakesTheNewerWhole() {
        val a = p(c("it", "normal", 100), model = "m1")
        val b = p(c("en", "normal", 200), model = "m2")
        assertEquals("m2", SpeakerProfileMerge.merge(a, b).modelId)
        assertEquals("m1", SpeakerProfileMerge.merge(a, p(c("en", "normal", 50), model = "m2")).modelId)
    }

    @Test fun wireRoundTripKeepsEverythingButTheUserId() {
        val a = p(c("it", "normal", 100, 0.25f), c("fr", "far", 120, -1f))
        assertEquals(a, a.toWire().toProfile("alice"))
    }

    @Test fun newDeviceAdoptsTheServersProfile() = runTest {
        val remote = Fake(p(c("it", "normal", 100)).toWire())
        val out = VoiceProfileSync.pull(remote, null, "alice", "m1", shared = false)
        assertIs<SyncOutcome.Updated>(out)
        assertEquals(1, out.profile.centroids.size)
    }

    @Test fun serverModelDifferentFromOursIsReportedNotUsed() = runTest {
        val remote = Fake(p(c("it", "normal", 100), model = "m9").toWire())
        assertEquals(SyncOutcome.ModelMismatch("m9"), VoiceProfileSync.pull(remote, null, "alice", "m1", shared = true))
    }

    @Test fun aLocalProfileNotYetSharedIsNeverMixedWithTheServers() = runTest {
        val remote = Fake(p(c("fr", "normal", 200)).toWire())
        val local = p(c("it", "normal", 100))
        assertEquals(SyncOutcome.Unchanged, VoiceProfileSync.pull(remote, local, "alice", "m1", shared = false))
    }

    @Test fun sharedLocalAndServerMerge() = runTest {
        val remote = Fake(p(c("fr", "normal", 200)).toWire())
        val local = p(c("it", "normal", 100))
        val out = VoiceProfileSync.pull(remote, local, "alice", "m1", shared = true)
        assertIs<SyncOutcome.Updated>(out)
        assertEquals(setOf("it", "fr"), out.profile.languages.toSet())
    }

    @Test fun offlinePullFailsSoftAndLocalKeepsWorking() = runTest {
        val out = VoiceProfileSync.pull(Fake(down = true), p(c("it", "normal", 1)), "alice", "m1", shared = true)
        assertIs<SyncOutcome.Failed>(out)
    }

    @Test fun pushAdoptsTheMergedResult() = runTest {
        val remote = Fake(p(c("fr", "normal", 200)).toWire())
        val out = VoiceProfileSync.push(remote, p(c("it", "normal", 300)), "alice")
        assertIs<SyncOutcome.Updated>(out)
        assertEquals(setOf("it", "fr"), out.profile.languages.toSet())
    }

    @Test fun replaceRemovesALanguageEverywhere() = runTest {
        val remote = Fake(p(c("it", "normal", 100), c("fr", "normal", 120)).toWire())
        VoiceProfileSync.push(remote, p(c("it", "normal", 100)), "alice", replace = true)
        assertEquals(listOf("it"), remote.stored!!.centroids.map { it.lang })
    }

    @Test fun deleteEverywhereHitsTheServer() = runTest {
        val remote = Fake(p(c("it", "normal", 1)).toWire())
        VoiceProfileSync.deleteEverywhere(remote)
        assertEquals(1, remote.deleted)
        assertNull(remote.stored)
        assertTrue(VoiceProfileSync.deleteEverywhere(Fake(down = true)) is SyncOutcome.Failed)
    }

    @Test fun serverWithoutAProfileAfterHavingSyncedMeansDeleted() = runTest {
        val local = p(c("it", "normal", 100))
        assertEquals(SyncOutcome.Deleted, VoiceProfileSync.pull(Fake(null), local, "alice", "m1", shared = true, hadSynced = true))
    }

    @Test fun serverWithoutAProfileBeforeAnySyncLeavesTheLocalOneAlone() = runTest {
        val local = p(c("it", "normal", 100))
        assertEquals(SyncOutcome.Unchanged, VoiceProfileSync.pull(Fake(null), local, "alice", "m1", shared = true, hadSynced = false))
        assertEquals(SyncOutcome.Unchanged, VoiceProfileSync.pull(Fake(null), null, "alice", "m1", shared = true, hadSynced = true))
    }

    @Test fun anOfflineServerNeverCountsAsDeleted() = runTest {
        val out = VoiceProfileSync.pull(Fake(down = true), p(c("it", "normal", 1)), "alice", "m1", shared = true, hadSynced = true)
        assertIs<SyncOutcome.Failed>(out)
    }

    @Test fun identicalProfilesAreInSync() = runTest {
        val local = p(c("it", "normal", 100))
        assertEquals(SyncOutcome.InSync, VoiceProfileSync.pull(Fake(local.toWire()), local, "alice", "m1", shared = true))
    }

    @Test fun deleteThenPullOnAnotherDeviceDropsItsCopy() = runTest {
        val remote = Fake(p(c("it", "normal", 100)).toWire())
        val deviceB = p(c("it", "normal", 100))
        VoiceProfileSync.deleteEverywhere(remote)                                   // device A: «delete everywhere»
        assertEquals(SyncOutcome.Deleted, VoiceProfileSync.pull(remote, deviceB, "alice", "m1", shared = true, hadSynced = true))
    }
}
