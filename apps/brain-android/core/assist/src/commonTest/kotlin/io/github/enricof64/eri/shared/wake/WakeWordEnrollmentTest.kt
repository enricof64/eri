// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.wake.EnrollEvent
import io.github.enricof64.eri.shared.assist.voice.wake.EnrollState
import io.github.enricof64.eri.shared.assist.voice.wake.KwsParams
import io.github.enricof64.eri.shared.assist.voice.wake.SampleProblem
import io.github.enricof64.eri.shared.assist.voice.wake.StaleReason
import io.github.enricof64.eri.shared.assist.voice.wake.TestState
import io.github.enricof64.eri.shared.assist.voice.wake.TuneResult
import io.github.enricof64.eri.shared.assist.voice.wake.TuneStatus
import io.github.enricof64.eri.shared.assist.voice.wake.WakeSampleQuality
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordEnrollment
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordReject
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordResolver
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordTest
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordTuner
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue

class WakeWordEnrollmentTest {
    private val v = WakeFixtures.vocab
    private fun step(s: EnrollState, e: EnrollEvent) = WakeWordEnrollment.reduce(s, e)

    private fun recording(): EnrollState.Recording {
        var s: EnrollState = step(EnrollState.Idle, EnrollEvent.Start("Nova", v))
        assertTrue(s is EnrollState.NeedsConsent)
        s = step(s, EnrollEvent.ConsentGiven)
        return s as EnrollState.Recording
    }

    @Test fun nothingIsRecordedBeforeConsent() {
        val s = step(EnrollState.Idle, EnrollEvent.Start("Nova", v))
        assertTrue(s is EnrollState.NeedsConsent)
        // a take arriving without consent is ignored
        assertSame(s, step(s, EnrollEvent.TakeRecorded(null)))
    }

    @Test fun anUnusableNameEndsInRejectedWithTheReason() {
        assertEquals(EnrollState.Rejected(WakeWordReject.TOO_SHORT), step(EnrollState.Idle, EnrollEvent.Start("Al", v)))
    }

    @Test fun threeGoodTakesLeadToAnalysis() {
        var s: EnrollState = recording()
        assertEquals(0, (s as EnrollState.Recording).index)
        s = step(s, EnrollEvent.TakeRecorded(null)); assertEquals(1, (s as EnrollState.Recording).index)
        s = step(s, EnrollEvent.TakeRecorded(null)); assertEquals(2, (s as EnrollState.Recording).index)
        s = step(s, EnrollEvent.TakeRecorded(null))
        assertTrue(s is EnrollState.Analysing)
    }

    @Test fun aBadTakeIsAskedAgainWithoutLosingTheGoodOnes() {
        var s: EnrollState = recording()
        s = step(s, EnrollEvent.TakeRecorded(null))
        s = step(s, EnrollEvent.TakeRecorded(SampleProblem.TOO_SHORT))
        s as EnrollState.Recording
        assertEquals(1, s.index)
        assertEquals(SampleProblem.TOO_SHORT, s.problem)
        s = step(s, EnrollEvent.TakeRecorded(null)) as EnrollState.Recording
        assertEquals(2, s.index)
        assertNull(s.problem)
    }

    @Test fun cancelDropsEverythingAtAnyPoint() {
        assertEquals(EnrollState.Idle, step(recording(), EnrollEvent.Cancel))
        assertEquals(EnrollState.Idle, step(EnrollState.Idle, EnrollEvent.Cancel))
    }

    @Test fun aFailedResultIsNotAdoptable() {
        var s: EnrollState = recording()
        repeat(3) { s = step(s, EnrollEvent.TakeRecorded(null)) }
        val failed = TuneResult(TuneStatus.FAILED, KwsParams(4.0, 0.03), 0, 3)
        s = step(s, EnrollEvent.Analysed(failed))
        assertTrue(s is EnrollState.Finished)
        assertFalse(WakeWordEnrollment.adoptable(s))
        assertNull(WakeWordProfile.of("Nova", failed, 1L))
        // and the person can start over from the same word
        assertTrue(step(s, EnrollEvent.Restart) is EnrollState.NeedsConsent)
    }

    @Test fun aVerifiedResultBecomesAProfileWithNoAudioFields() {
        val r = TuneResult(TuneStatus.VERIFIED, KwsParams(3.0, 0.05), 3, 3)
        val p = WakeWordProfile.of("Nova", r, 42L)!!
        assertEquals("VERIFIED", p.status)
        assertEquals(KwsParams(3.0, 0.05), p.params)
        // privacy: what goes to the server is the name, the consent time and the two tuning numbers: no samples
        val w = p.toWire()
        assertEquals("Nova", w.name)
        assertEquals(42L, w.consentAt)
        assertTrue(w.samples.isEmpty())
        assertEquals(KwsParams(3.0, 0.05), KwsParams(w.tuning!!.boost, w.tuning!!.threshold))
        assertTrue(w.extraLines.isEmpty())
        // the phone's own copy is name + numbers too
        val j = kotlinx.serialization.json.Json { encodeDefaults = true }
        val keys = (j.parseToJsonElement(j.encodeToString(WakeWordProfile.serializer(), p)) as kotlinx.serialization.json.JsonObject).keys
        assertEquals(setOf("name", "boost", "threshold", "status", "enrolledAt", "modelId", "version"), keys)
    }

    // --- sample quality ---

    @Test fun takeQualityRules() {
        assertEquals(SampleProblem.NO_VOICE, WakeSampleQuality.evaluate(0, 0f))
        assertEquals(SampleProblem.TOO_SHORT, WakeSampleQuality.evaluate(200, 0f))
        assertEquals(SampleProblem.TOO_LONG, WakeSampleQuality.evaluate(9_000, 0f))
        assertEquals(SampleProblem.CLIPPING, WakeSampleQuality.evaluate(1_000, 0.1f))
        assertNull(WakeSampleQuality.evaluate(1_000, 0.001f))
    }

    // --- tuner ---

    @Test fun theStrictestSettingThatHearsEverySampleWins() {
        val base = KwsParams(3.0, 0.05)
        val r = WakeWordTuner.tune(base, 3, hears = { p, _ -> p.boost >= 3.5 })
        assertEquals(TuneStatus.VERIFIED, r.status)
        assertEquals(3, r.hits)
        assertTrue(r.params.boost >= 3.5)
        // never stricter than the starting class
        assertTrue(r.params.looseness >= base.looseness - 1e-9)
    }

    @Test fun tuningNeverLeavesTheSafeBounds() {
        for (c in WakeWordTuner.candidates(KwsParams(2.0, 0.10))) {
            assertTrue(c.boost in KwsParams.MIN_BOOST..KwsParams.MAX_BOOST)
            assertTrue(c.threshold in KwsParams.MIN_THRESHOLD..KwsParams.MAX_THRESHOLD)
        }
        val r = WakeWordTuner.tune(KwsParams(3.0, 0.05), 3, hears = { _, _ -> false })
        assertEquals(TuneStatus.FAILED, r.status)
        assertEquals(0, r.hits)
    }

    @Test fun twoOfThreeIsMarginalOneOfThreeFails() {
        val two = WakeWordTuner.tune(KwsParams(3.0, 0.05), 3, hears = { _, i -> i < 2 })
        assertEquals(TuneStatus.MARGINAL, two.status)
        assertEquals(2, two.hits)
        val one = WakeWordTuner.tune(KwsParams(3.0, 0.05), 3, hears = { _, i -> i == 0 })
        assertEquals(TuneStatus.FAILED, one.status)
    }

    @Test fun aSettingThatFiresOnTheControlAudioIsSkipped() {
        val loud = WakeWordTuner.tune(
            KwsParams(3.0, 0.05), 3,
            hears = { _, _ -> true },
            fires = { p -> p.boost < 3.5 },
        )
        assertEquals(TuneStatus.VERIFIED, loud.status)
        assertTrue(loud.params.boost >= 3.5)
        // if every setting fires on the control audio, nothing is adopted
        val none = WakeWordTuner.tune(KwsParams(3.0, 0.05), 3, hears = { _, _ -> true }, fires = { true })
        assertEquals(TuneStatus.FAILED, none.status)
    }

    // --- resolver: fallback to Hey ERI until enrolled ---

    private val profile = WakeWordProfile("Nova", 3.0, 0.05, "VERIFIED", 1L)

    @Test fun notEnrolledMeansHeyEri() {
        val r = WakeWordResolver.resolve("Nova", null, v)
        assertSame(VoicePacks.WAKE_WORD, r.spec)
        assertFalse(r.custom)
    }

    @Test fun enrolledForThisNameMeansTheCustomWord() {
        val r = WakeWordResolver.resolve("nova", profile, v)
        assertTrue(r.custom)
        assertEquals("Hey nova", r.spec.label)
        assertTrue(r.spec.keywords.contains("▁NO V A :3.0 #0.05"))
    }

    private val cached = io.github.enricof64.eri.shared.assist.voice.wake.CachedServerSpec(
        "Nova", "Hey Nova", "▁HE Y ▁NO V A :2.4 #0.09 @NOVA", true, "abc123",
    )

    @Test fun theServersLinesWinWhenTheyWereMadeWithThisVocabulary() {
        val r = WakeWordResolver.resolve("Nova", profile, v, server = cached, localBpeSha256 = "ABC123")
        assertTrue(r.custom)
        assertEquals("Hey Nova", r.spec.label)
        assertEquals("▁HE Y ▁NO V A :2.4 #0.09 @NOVA", r.spec.keywords)
    }

    @Test fun aServerSpecForAnotherVocabularyOrNameOrNotEnrolledIsIgnored() {
        assertTrue(WakeWordResolver.resolve("Nova", profile, v, server = cached, localBpeSha256 = "other").spec.keywords.contains(":3.0 #0.05"))
        assertTrue(WakeWordResolver.resolve("Nova", profile, v, server = cached.copy(name = "Luna"), localBpeSha256 = "abc123").spec.keywords.contains(":3.0 #0.05"))
        assertTrue(WakeWordResolver.resolve("Nova", profile, v, server = cached.copy(enrolled = false), localBpeSha256 = "abc123").spec.keywords.contains(":3.0 #0.05"))
        assertTrue(WakeWordResolver.resolve("Nova", profile, v, server = cached.copy(bpeSha256 = ""), localBpeSha256 = null).spec.keywords.contains(":3.0 #0.05"))
    }

    @Test fun offlineWithNoTokenizerAndNoServerSpecFallsBack() {
        assertFalse(WakeWordResolver.resolve("Nova", profile, null).custom)
    }

    @Test fun aRenamedAssistantOrAnotherModelFallsBackToHeyEri() {
        val renamed = WakeWordResolver.resolve("Luna", profile, v)
        assertFalse(renamed.custom); assertEquals(StaleReason.NAME_CHANGED, renamed.staleReason)
        assertSame(VoicePacks.WAKE_WORD, renamed.spec)
        val otherModel = WakeWordResolver.resolve("Nova", profile.copy(modelId = "future"), v)
        assertEquals(StaleReason.MODEL_CHANGED, otherModel.staleReason)
        assertFalse(WakeWordResolver.resolve("", profile, v).custom)
        assertFalse(WakeWordResolver.resolve("Nova", profile, null).custom)
    }

    // --- test button ---

    @Test fun theTestButtonReportsTheFirstHitOrTimesOut() {
        var s: TestState = WakeWordTest.start()
        s = WakeWordTest.tick(s, 500, false); assertTrue(s is TestState.Listening)
        s = WakeWordTest.tick(s, 700, true); assertEquals(TestState.Heard(1_200), s)
        // a result is final
        assertEquals(s, WakeWordTest.tick(s, 100, false))
        var t: TestState = WakeWordTest.start()
        repeat(10) { t = WakeWordTest.tick(t, 1_000, false) }
        assertEquals(TestState.TimedOut, t)
    }
}
