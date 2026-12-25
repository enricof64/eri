// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class UploadMachineTest {
    private val opId = "0190c0de-0000-4000-8000-0000000000a1"
    private val content = "hello ERI Files".encodeToByteArray()
    private fun job(path: String = "Notes/hello.txt", id: String = "j1", at: Long = 1000) =
        UploadJob(id, "alice", UploadRequest(opId, path, content.size.toLong(), createOnly = true), "content://invented/1", at)

    private fun r(j: UploadJob, e: UploadEvent) = UploadMachine.reduce(j, e)
    private fun fx(j: UploadJob, now: Long = 0) = UploadMachine.effectFor(j, now)

    // ---- transitions ----
    @Test fun happyPath() {
        var j = job()
        assertIs<UploadEffect.Open>(fx(j))
        j = r(j, UploadEvent.Begin(0)); assertEquals(UploadState.OPENING, j.state)
        j = r(j, UploadEvent.Opened(UploadHandle("u1", 0))); assertEquals(UploadState.UPLOADING, j.state)
        assertEquals(UploadEffect.Append("u1", 0, content.size.toLong()), fx(j))
        j = r(j, UploadEvent.Appended(content.size.toLong()))
        assertEquals(UploadEffect.Commit("u1"), fx(j))
        j = r(j, UploadEvent.Begin(5_000)); assertEquals(UploadState.COMMITTING, j.state); assertEquals(5L, j.commitSentAtSec)
        j = r(j, UploadEvent.Committed(FileItem("item1", "hello.txt")))
        assertEquals(UploadState.DONE, j.state); assertEquals("item1", j.resultItemId)
        assertEquals(UploadEffect.None, fx(j))
    }

    @Test fun anEmptyFileOpensThenCommits() {
        var j = job().let { it.copy(request = it.request.copy(size = 0)) }
        j = r(r(j, UploadEvent.Begin(0)), UploadEvent.Opened(UploadHandle("u1", 0)))
        assertEquals(UploadEffect.Commit("u1"), fx(j))
    }

    @Test fun restartDuringCommitGoesToCheckingAndLooksUpFirst() {
        var j = job().copy(state = UploadState.COMMITTING, uploadId = "u1", offset = 15, offsetVerified = true, commitSentAtSec = 7)
        j = r(j, UploadEvent.Restarted)
        assertEquals(UploadState.CHECKING, j.state)
        assertEquals(UploadEffect.LookupOp(opId, 7), fx(j))
    }

    @Test fun restartWhileUploadingVerifiesTheOffsetFirst() {
        var j = job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 8, offsetVerified = true)
        j = r(j, UploadEvent.Restarted)
        assertEquals(UploadEffect.QueryOffset("u1"), fx(j))
        j = r(j, UploadEvent.OffsetIs(12))
        assertEquals(UploadEffect.Append("u1", 12, content.size.toLong()), fx(j))
    }

    @Test fun restartDuringOpenReopensItIsHarmless() {
        assertEquals(UploadState.QUEUED, r(job().copy(state = UploadState.OPENING), UploadEvent.Restarted).state)
    }

    @Test fun aLostCommitAnswerGoesToCheckingNotToFailed() {
        val j = r(job().copy(state = UploadState.COMMITTING, uploadId = "u1", offset = 15, offsetVerified = true), UploadEvent.Failed(FilesError.Unreachable(), 10))
        assertEquals(UploadState.CHECKING, j.state)
    }

    @Test fun aSessionThatAnswers404IsLookedUpBeforeReopening() {
        var j = job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 15, offsetVerified = false)
        j = r(j, UploadEvent.Failed(FilesError.NotFound(), 10))
        assertEquals(UploadState.CHECKING, j.state)
        assertIs<UploadEffect.LookupOp>(fx(j))
        // applied: done, no second upload
        assertEquals(UploadState.DONE, r(j, UploadEvent.OpAnswer(OpStatus.Applied(OpRecord(opId, "upload", "item9")))).state)
        // not applied and the session is gone: a fresh session, same operation id, same request
        val again = r(j, UploadEvent.OpAnswer(OpStatus.NotApplied(0)))
        assertEquals(UploadState.QUEUED, again.state); assertNull(again.uploadId); assertEquals(opId, again.request.opId)
    }

    @Test fun anExpiredAnswerBlocksForAPersonNeverAssumesFailure() {
        val j = r(job().copy(state = UploadState.CHECKING), UploadEvent.OpAnswer(OpStatus.Expired(99)))
        assertEquals(UploadState.BLOCKED, j.state); assertEquals(BlockReason.OP_EXPIRED, j.blocked)
        assertEquals(UploadEffect.None, fx(j))
        // retry means check again, not send blindly
        assertEquals(UploadState.CHECKING, r(j, UploadEvent.Retry(0)).state)
    }

    @Test fun offsetMismatchResumesFromTheServersOffset() {
        val j = r(job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 8, offsetVerified = true), UploadEvent.Failed(FilesError.OffsetMismatch(4), 0))
        assertEquals(4L, j.offset); assertEquals(UploadState.UPLOADING, j.state)
    }

    @Test fun transientFailuresBackOffAndKeepPlace() {
        var j = job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 4, offsetVerified = true)
        j = r(j, UploadEvent.Failed(FilesError.Busy(), 1_000))
        assertEquals(UploadState.UPLOADING, j.state); assertEquals(1, j.attempts); assertEquals(1_000 + 2_000, j.notBeforeMs)
        assertEquals(UploadEffect.Wait(3_000), fx(j, 1_500))
        assertIs<UploadEffect.QueryOffset>(fx(j, 3_000))
    }

    @Test fun aLostConnectionDoesNotUseUpAttempts() {
        var j = job()
        repeat(50) { j = r(j, UploadEvent.Failed(FilesError.Unreachable(), 0)) }
        assertEquals(0, j.attempts); assertEquals(UploadState.QUEUED, j.state)
    }

    @Test fun serverErrorsGiveUpAfterTheLimitThenAPersonRetries() {
        var j = job()
        repeat(UploadMachine.MAX_ATTEMPTS) { j = r(j, UploadEvent.Failed(FilesError.Server(500), 0)) }
        assertEquals(UploadState.BLOCKED, j.state); assertEquals(BlockReason.GAVE_UP, j.blocked)
        j = r(j, UploadEvent.Retry(5)); assertEquals(UploadState.QUEUED, j.state); assertEquals(0, j.attempts)
    }

    @Test fun backoffIsExponentialAndCapped() {
        assertEquals(listOf(2_000L, 4_000L, 8_000L), (0..2).map { UploadMachine.backoffMs(it) })
        assertEquals(UploadMachine.BACKOFF_CAP_MS, UploadMachine.backoffMs(50))
    }

    @Test fun errorsThatNeedAPersonBlockWithTheRightReason() {
        fun reason(e: FilesError) = r(job().copy(state = UploadState.COMMITTING, uploadId = "u"), UploadEvent.Failed(e, 0)).blocked
        assertEquals(BlockReason.CONFLICT, reason(FilesError.Stale(null)))
        assertEquals(BlockReason.CONFLICT, reason(FilesError.ItemMismatch(null)))
        assertEquals(BlockReason.CONFLICT, reason(FilesError.ExternalChange()))
        assertEquals(BlockReason.NAME_COLLISION, reason(FilesError.NameExists()))
        assertEquals(BlockReason.INVALID_NAME, reason(FilesError.InvalidName()))
        assertEquals(BlockReason.QUOTA, reason(FilesError.Quota(1, 1, 1)))
        assertEquals(BlockReason.TOO_LARGE, reason(FilesError.TooLarge()))
        assertEquals(BlockReason.AUTH, reason(FilesError.Unauthorized()))
        assertEquals(BlockReason.FORBIDDEN, reason(FilesError.Forbidden()))
        assertEquals(BlockReason.INTERNAL, reason(FilesError.OpIdReused()))
        assertEquals(BlockReason.UNSUPPORTED, reason(FilesError.CapabilityMissing(Capability.WRITE)))
    }

    @Test fun opIdReusedIsNeverRetriedByAPerson() {
        val j = r(job(), UploadEvent.Failed(FilesError.OpIdReused(), 0))
        assertEquals(j, r(j, UploadEvent.Retry(0)))
    }

    @Test fun retryOnAConflictChangesNothingAndResolveNeedsANewRequestAndANewId() {
        for (why in listOf(BlockReason.CONFLICT, BlockReason.NAME_COLLISION, BlockReason.INVALID_NAME, BlockReason.TOO_LARGE, BlockReason.UNSUPPORTED)) {
            val j = job().copy(state = UploadState.BLOCKED, blocked = why, uploadId = "u1")
            assertEquals(j, r(j, UploadEvent.Retry(5)), "retry must not loop back into $why")
        }
        val blocked = job().copy(state = UploadState.BLOCKED, blocked = BlockReason.CONFLICT)
        val keepBoth = blocked.request.copy(opId = "0190c0de-0000-4000-8000-0000000000b2", path = "Notes/hello (copy).txt")
        val (old, fresh) = UploadMachine.resolve(blocked, keepBoth, "j2", 50)!!
        assertEquals(UploadState.CANCELLED, old.state)
        assertEquals(UploadState.QUEUED, fresh.state); assertTrue(fresh.request.opId != blocked.request.opId); assertNull(fresh.uploadId)
        assertNull(UploadMachine.resolve(blocked, blocked.request, "j3", 50), "the same id cannot carry another request")
        assertNull(UploadMachine.resolve(job(), keepBoth, "j3", 50), "only a blocked job is resolved")
    }

    @Test fun quotaAndSignInRetryWithTheSameRequest() {
        for (why in listOf(BlockReason.QUOTA, BlockReason.AUTH, BlockReason.FORBIDDEN, BlockReason.GAVE_UP))
            assertEquals(UploadState.QUEUED, r(job().copy(state = UploadState.BLOCKED, blocked = why), UploadEvent.Retry(5)).state)
    }

    @Test fun sizeMismatchRestartsTheSessionKeepingTheOperationId() {
        val j = r(job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 3, offsetVerified = true), UploadEvent.Failed(FilesError.SizeMismatch(), 0))
        assertEquals(UploadState.QUEUED, j.state); assertNull(j.uploadId); assertEquals(0L, j.offset); assertEquals(opId, j.request.opId)
    }

    @Test fun aFileThatKeepsChangingUnderTheUploadStopsAfterFewSessions() {
        // every new session opens fine (which resets the attempts), so only the count of mismatches can end this
        var j = job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 3, offsetVerified = true)
        repeat(UploadMachine.MAX_MISMATCHES - 1) {
            j = r(j, UploadEvent.Failed(FilesError.HashMismatch(), 0))
            assertEquals(UploadState.QUEUED, j.state)
            j = r(r(j, UploadEvent.Begin(0)), UploadEvent.Opened(UploadHandle("u2", 0)))
        }
        j = r(j, UploadEvent.Failed(FilesError.HashMismatch(), 0))
        assertEquals(UploadState.BLOCKED, j.state); assertEquals(BlockReason.GAVE_UP, j.blocked)
        // a person's retry starts the count again
        assertEquals(0, r(j, UploadEvent.Retry(5)).mismatches)
    }

    @Test fun terminalJobsDoNotMove() {
        val d = job().copy(state = UploadState.DONE)
        assertEquals(d, r(d, UploadEvent.Cancel)); assertEquals(d, r(d, UploadEvent.Failed(FilesError.Busy(), 0)))
    }

    @Test fun jobsSurviveJsonRoundTrip() {
        val j = job().copy(state = UploadState.UPLOADING, uploadId = "u1", offset = 4, blocked = null)
        assertEquals(j, FilesJson.decodeFromString(UploadJob.serializer(), FilesJson.encodeToString(UploadJob.serializer(), j)))
    }

    // ---- against the fake, with a process death at EVERY upload call and EVERY save ----
    private suspend fun runWithDeathAt(point: Int, after: Boolean, loseAnswer: Boolean): Triple<FakeBackend, UploadJob, Int> {
        val fake = FakeBackend().also { it.loseNextCommitAnswer = loseAnswer }
        val raw = MemoryUploadStore()
        val chaos = Chaos(point, after)
        val j0 = job()
        raw.save(j0)
        var deaths = 0
        // life 1: dies somewhere
        try { TestDriver(CrashyBackend(fake, chaos), CrashyStore(raw, chaos), content).runToEnd("j1") } catch (_: Crash) { deaths++ }
        // life 2..: a new process; the store is what survived. Nothing dies any more.
        chaos.target = -1
        raw.save(UploadMachine.reduce(raw.load().first(), UploadEvent.Restarted))
        val end = TestDriver(CrashyBackend(fake, chaos), CrashyStore(raw, chaos), content).runToEnd("j1")
        return Triple(fake, end, deaths)
    }

    @Test fun diesAtEveryPointAndTheFileLandsExactlyOnce() = runTest {
        var points = 0
        for (loseAnswer in listOf(false, true)) for (after in listOf(false, true)) {
            for (p in 0..40) {
                val (fake, end, deaths) = runWithDeathAt(p, after, loseAnswer)
                assertTrue(end.lastError != "op_id_reused", "the request was never changed under its id, p=$p")
                assertEquals(UploadState.DONE, end.state, "p=$p after=$after lose=$loseAnswer: ${end.state} ${end.lastError}")
                val hits = fake.searchNames("hello.txt", "alice")
                assertEquals(1, hits.size, "exactly one file, p=$p after=$after lose=$loseAnswer")
                assertEquals(1L, hits[0].contentRev, "the content was committed once, p=$p after=$after lose=$loseAnswer")
                assertEquals(content.toList(), fake.readContent("alice", hits[0].id).toList())
                if (deaths == 0) { points = maxOf(points, p); break }
            }
        }
        assertTrue(points > 6, "the sweep covered the whole upload ($points points)")
    }

    @Test fun aLostCommitAnswerIsResolvedByTheLookupWithoutResending() = runTest {
        val fake = FakeBackend().also { it.loseNextCommitAnswer = true }
        val store = MemoryUploadStore().also { it.save(job()) }
        val end = TestDriver(fake, store, content).runToEnd("j1")
        assertEquals(UploadState.DONE, end.state)
        assertEquals(1, fake.callLog.count { it == "commitUpload" }, "the commit is sent once")
        assertTrue("opStatus" in fake.callLog)
    }

    @Test fun anExpiredLookupBlocksAndNothingIsSentAgain() = runTest {
        val fake = FakeBackend().also { it.opFloorSec = Long.MAX_VALUE / 2 }
        val j = job().copy(state = UploadState.CHECKING, uploadId = "gone", commitSentAtSec = 5)
        val store = MemoryUploadStore().also { it.save(j) }
        val end = TestDriver(fake, store, content).runToEnd("j1")
        assertEquals(BlockReason.OP_EXPIRED, end.blocked)
        assertTrue(fake.callLog.none { it == "openUpload" || it == "commitUpload" })
    }

    @Test fun quotaBlocksForAPerson() = runTest {
        val fake = FakeBackend()
        val big = job().let { it.copy(request = it.request.copy(size = 50_000_000)) }
        val store = MemoryUploadStore().also { it.save(big) }
        val end = TestDriver(fake, store, ByteArray(0)).runToEnd("j1")
        assertEquals(BlockReason.QUOTA, end.blocked)
    }

    @Test fun replacingWithAStaleBaseIsAConflictNotAnOverwrite() = runTest {
        val fake = FakeBackend()
        val existing = fake.searchNames("shopping.md", "alice").single()
        val req = UploadRequest(opId, "Notes/shopping.md", content.size.toLong(), baseContentRev = existing.contentRev + 5)
        val store = MemoryUploadStore().also { it.save(UploadJob("j1", "alice", req, "s", 1)) }
        val end = TestDriver(fake, store, content).runToEnd("j1")
        assertEquals(BlockReason.CONFLICT, end.blocked)
        assertEquals("# Shopping\n- bread\n", fake.readContent("alice", existing.id).decodeToString())
    }

    @Test fun invalidArgumentsAreRefusedByGate() = runTest {
        assertFailsWith<FilesError.CapabilityMissing> { GatedBackend(FakeBackend(Capabilities.NONE)).openUpload("alice", job().request) }
    }
}
