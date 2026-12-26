// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri

import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_auth_bad_request
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_decode
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_cleartext
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_network
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_oidc_cancelled
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_oidc_other
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_server
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_err_token_rejected
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.humanMessageRes
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// The mapping is asserted on resource ids, not on translated text: the words live in the
// en/it resource files and change without touching this test.
class OnboardingMessagesTest {
    @Test fun oidcCodesAreMapped() {
        assertEquals(Res.string.onboarding_err_oidc_cancelled to emptyList(), BrainApiException(0, "oidc.cancelled", "").humanMessageRes())
        assertEquals(Res.string.onboarding_err_oidc_other to listOf("boom"), BrainApiException(0, "oidc.other", "boom").humanMessageRes())
    }

    @Test fun anAppTheServerDoesNotKnowYetIsSaidInPlainWords() {
        // a server older than the app's registration answers 400 auth.bad_request: not the server's "device: kind app|cli, ..." text
        assertEquals(Res.string.onboarding_err_auth_bad_request to emptyList(), BrainApiException(400, "auth.bad_request", "device: kind app|cli").humanMessageRes())
    }

    @Test fun networkAndAuthErrorsAreMapped() {
        assertEquals(Res.string.onboarding_err_network to listOf("timeout"), BrainApiException(0, "network", "timeout").humanMessageRes())
        assertEquals(Res.string.onboarding_err_token_rejected to emptyList(), BrainApiException(401, "auth", "no").humanMessageRes())
        assertEquals(Res.string.onboarding_err_server to listOf(503, "down"), BrainApiException(503, "x", "down").humanMessageRes())
        assertEquals(Res.string.onboarding_err_decode to emptyList(), BrainApiException(200, "decode", "").humanMessageRes())
    }

    @Test fun plainHttpRefusedByAndroidSaysHttpsNotLan() {
        val raw = "CLEARTEXT communication to 10.255.255.1 not permitted by network security policy"
        assertEquals(Res.string.onboarding_err_cleartext to emptyList(), BrainApiException(0, "network", raw).humanMessageRes())
    }

    @Test fun anUnknownErrorKeepsTheServersOwnWords() {
        assertNull(BrainApiException(418, "teapot", "short and stout").humanMessageRes())
    }
}
