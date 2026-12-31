// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.VideoKeypadAction
import kotlin.test.Test
import kotlin.test.assertEquals

class VideoKeypadActionTest {
    @Test fun flagOffIsAlwaysThePlaceholder() {
        assertEquals(VideoKeypadAction.DISABLED, VideoKeypadAction.of(false, ""))
        assertEquals(VideoKeypadAction.DISABLED, VideoKeypadAction.of(false, "+39 333 555 0101"))
    }

    @Test fun emptyNumberStartsACall() {
        assertEquals(VideoKeypadAction.START, VideoKeypadAction.of(true, ""))
        assertEquals(VideoKeypadAction.START, VideoKeypadAction.of(true, "  "))
    }

    @Test fun typedNumberInvites() {
        assertEquals(VideoKeypadAction.INVITE, VideoKeypadAction.of(true, "3335550101"))
    }
}
