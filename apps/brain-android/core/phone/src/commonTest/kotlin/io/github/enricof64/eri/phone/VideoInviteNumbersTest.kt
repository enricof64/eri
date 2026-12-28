// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.LabelledValue
import io.github.enricof64.eri.phone.domain.VideoInviteNumbers
import kotlin.test.Test
import kotlin.test.assertEquals

class VideoInviteNumbersTest {
    private fun p(v: String, t: Int?) = LabelledValue(v, "k", typeCode = t)

    @Test fun mobilesWinOverLandlines() {
        val r = VideoInviteNumbers.candidates(listOf(p("+39 011 555 0100", 1), p("+39 333 555 0101", 2)))
        assertEquals(listOf("+39 333 555 0101"), r)
    }

    @Test fun severalMobilesAreAllOffered() {
        val r = VideoInviteNumbers.candidates(listOf(p("+39 333 555 0101", 2), p("+39 333 555 0102", 17)))
        assertEquals(2, r.size)
    }

    @Test fun sameNumberTwiceIsOne() {
        assertEquals(1, VideoInviteNumbers.candidates(listOf(p("+39 333 555 0101", 2), p("+393335550101", 2))).size)
    }

    @Test fun landlineOnlyFallsBackToTheCallNumber() {
        assertEquals(listOf("+39 333 555 0199"), VideoInviteNumbers.candidates(listOf(p("+39 011 555 0100", 1)), listOf("+39 333 555 0199")))
        assertEquals(emptyList(), VideoInviteNumbers.candidates(emptyList(), emptyList()))
    }
}
