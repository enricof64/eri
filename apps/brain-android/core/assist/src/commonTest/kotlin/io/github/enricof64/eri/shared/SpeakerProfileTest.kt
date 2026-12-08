// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentMath
import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentPlan
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCentroid
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCondition
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.TakeQuality
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

private fun c(lang: String, cond: String, v: List<Float>, at: Long) = SpeakerCentroid(lang, cond, v, at)

class SpeakerProfileTest {
    private val p = SpeakerProfile("u1", "m", 1L, listOf(c("it", "normal", listOf(1f, 0f), 1), c("it", "quiet", listOf(0.8f, 0.6f), 2)))

    @Test fun scoreIsTheBestCosineOverTheCentroids() {
        assertTrue(p.score(floatArrayOf(1f, 0f)) > 0.99f)
        assertTrue(p.score(floatArrayOf(0.8f, 0.6f)) > 0.99f, "matches the quiet centroid even though it is far from the normal one")
        assertTrue(p.score(floatArrayOf(0f, -1f)) < 0.1f)
        assertEquals(0f, SpeakerProfile("u", "m", 1L).score(floatArrayOf(1f, 0f)))
    }

    @Test fun theCapReplacesTheOldestOfTheSameKind() {
        var q = p
        for (i in 10L..15L) q = q.withCentroid(c("it", "normal", listOf(i.toFloat(), 1f), i))
        val normal = q.centroids.filter { it.lang == "it" && it.condition == "normal" }
        assertEquals(SpeakerProfile.MAX_PER_KIND, normal.size)
        assertTrue(normal.none { it.addedAt == 1L }, "the first one is gone")
        assertEquals(1, q.centroids.count { it.condition == "quiet" }, "other kinds are untouched")
    }

    @Test fun languagesCanBeAddedAndRemoved() {
        val q = p.withCentroid(c("fr", "normal", listOf(1f, 0f), 3))
        assertEquals(listOf("it", "fr"), q.languages)
        assertEquals(listOf("it"), q.withoutLanguage("fr").languages)
    }

    @Test fun encodeDecodeRoundTripAndGarbage() {
        val back = SpeakerProfile.decode(p.encode())
        assertEquals(p, back)
        assertNull(SpeakerProfile.decode("not json"))
    }

    @Test fun aProfileKeepsOnlyNumbersAndTags() {
        val text = p.encode()
        assertTrue("userId" in text && "centroids" in text && "vector" in text)
        assertFalse("audio" in text.lowercase() || "wav" in text.lowercase())
    }

    @Test fun firstLanguageDoesFiveStepsOthersThree() {
        assertEquals(5, EnrollmentPlan.steps("it", firstLanguage = true).size)
        val more = EnrollmentPlan.steps("fr", firstLanguage = false)
        assertEquals(listOf(SpeakerCondition.NORMAL, SpeakerCondition.QUIET, SpeakerCondition.LOUD), more.map { it.condition })
        assertTrue(more.all { it.script != null && it.lang == "fr" })
    }

    @Test fun everySupportedLanguageHasAThreeSentenceScriptAndOthersAreFreeSpeech() {
        for (l in EnrollmentPlan.SCRIPTED) assertEquals(3, EnrollmentPlan.script(l)?.size)
        val free = EnrollmentPlan.steps("pl", firstLanguage = true)
        assertTrue(free.all { it.script == null && it.lang == "free" })
        assertTrue(EnrollmentPlan.skippable(free.last()) && !EnrollmentPlan.skippable(free.first()))
    }

    @Test fun scriptsContainNothingPersonal() {
        for (l in EnrollmentPlan.SCRIPTED) EnrollmentPlan.script(l)!!.joinToString(" ").let {
            assertFalse(it.contains("@") || it.any { ch -> ch.isDigit() })
        }
    }

    @Test fun takeQuality() {
        assertFalse(TakeQuality.evaluate(5_000, 0f, 30.0, false).ok)
        assertFalse(TakeQuality.evaluate(10_000, 0.1f, 30.0, false).ok)
        assertFalse(TakeQuality.evaluate(10_000, 0f, 8.0, false).ok)
        assertTrue(TakeQuality.evaluate(10_000, 0f, 8.0, true).ok, "the noisy step expects a low SNR")
        assertTrue(TakeQuality.evaluate(10_000, 0f, null, false).ok)
    }

    @Test fun centroidIsTheNormalisedMeanOfTheWindows() {
        assertNull(EnrollmentMath.centroid(emptyList()))
        val w = listOf(floatArrayOf(1f, 0f), floatArrayOf(0.9f, 0.1f), floatArrayOf(1f, 0.1f))
        val cen = assertNotNull(EnrollmentMath.centroid(w))
        assertTrue(EnrollmentMath.coherence(w, cen) > 0.95f)
        assertTrue(EnrollmentMath.coherence(listOf(floatArrayOf(1f, 0f), floatArrayOf(0f, 1f)), floatArrayOf(1f, 0f)) < EnrollmentMath.MIN_COHERENCE + 0.1f)
    }
}
