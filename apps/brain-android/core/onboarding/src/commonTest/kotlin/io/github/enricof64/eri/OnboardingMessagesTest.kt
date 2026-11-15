package io.github.enricof64.eri

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.humanMessage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class OnboardingMessagesTest {
    @Test fun oidcCodesAreReadable() {
        assertEquals("Accesso annullato.", BrainApiException(0, "oidc.cancelled", "").humanMessage())
        assertTrue(BrainApiException(0, "oidc.other", "boom").humanMessage().endsWith("boom"))
    }

    @Test fun networkAndAuthErrorsAreTold() {
        assertTrue(BrainApiException(0, "network", "timeout").humanMessage().startsWith("Server non raggiungibile"))
        assertTrue(BrainApiException(401, "auth", "no").humanMessage().startsWith("Il server ha rifiutato il token"))
        assertTrue(BrainApiException(503, "x", "down").humanMessage().contains("(503)"))
    }
}
