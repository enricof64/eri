// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.ui.GifFailure
import io.github.enricof64.eri.messaggi.ui.GifTooBigException
import io.github.enricof64.eri.messaggi.ui.classifyGifFailure
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §707: a failed GIF send is told apart so the message can say what to do. */
class GifErrorsTest {
    @Test fun proxyLinkGoneMeansSearchAgain() = assertEquals(GifFailure.EXPIRED, classifyGifFailure(BrainApiException(404, "gifs.expired", "x")))
    @Test fun providerOrServerFailureIsADownloadProblem() = assertEquals(GifFailure.DOWNLOAD, classifyGifFailure(BrainApiException(502, "gifs.upstream", "x")))
    @Test fun networkAndAuthMeanOffline() {
        assertEquals(GifFailure.OFFLINE, classifyGifFailure(BrainApiException(0, "network", "x")))
        assertEquals(GifFailure.OFFLINE, classifyGifFailure(BrainApiException(401, "auth", "x")))
    }
    @Test fun homeserverLimitsAndRefusals() {
        assertEquals(GifFailure.TOO_BIG, classifyGifFailure(MatrixApiException(413, "M_TOO_LARGE", "x")))
        assertEquals(GifFailure.TOO_BIG, classifyGifFailure(GifTooBigException(1)))
        assertEquals(GifFailure.REFUSED, classifyGifFailure(MatrixApiException(403, "M_FORBIDDEN", "x")))
        assertEquals(GifFailure.OTHER, classifyGifFailure(IllegalStateException("x")))
    }
}
