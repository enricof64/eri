// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.secretcard

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The secure setup card, shared part (mirrors mem0-dashboard/tests/secret-card.test.mjs). */
class SecretCardStateTest {
    private val id = "sc_" + "0123456789abcdef".repeat(2)
    private val canary = "canary-value-for-the-shared-card-test"

    private fun view(phase: SecretCardPhase = SecretCardPhase.OPEN, isSet: Boolean = false) = SecretCardView(
        ref = SecretCardRef(id, "ab12cd34ab12cd34"), connector = "paperless", label = "Paperless-ngx", docs = "https://docs.paperless-ngx.com/",
        phase = phase, tries = 0, maxTries = 3,
        fields = listOf(
            SecretField("url", "Instance URL", "url", required = true, value = "https://paperless.example"),
            SecretField("token", "API token", "secret", required = true, secret = true, isSet = isSet)),
        outcome = null)

    @Test fun onlyAWellFormedIdAndNonceMakeACard() {
        assertEquals(SecretCardRef(id, "ab12cd34ab12cd34"), SecretCardRef.of(id, "ab12cd34ab12cd34"))
        assertNull(SecretCardRef.of(null, "ab12cd34"))
        assertNull(SecretCardRef.of(id, null))
        assertNull(SecretCardRef.of(id, ""))
        assertNull(SecretCardRef.of(id, "ZZZZZZZZ"))
        assertNull(SecretCardRef.of("mc_" + "0".repeat(32), "ab12cd34"))
        assertNull(SecretCardRef.of(id + "x", "ab12cd34"))
    }

    @Test fun saveSendsOnlyFilledFieldsTrimmedAndWipesTheForm() {
        val form = SecretCardForm(view())
        form.set("token", "  $canary  ")
        assertTrue(form.canSave)
        val body = form.toBody()
        assertEquals(mapOf("url" to "https://paperless.example", "token" to canary), body.values)
        assertEquals("ab12cd34ab12cd34", body.nonce)
        assertFalse(form.holdsValues())
        assertFalse(body.toString().contains(canary))
    }

    @Test fun aStoredSecretDoesNotBlockSaveAndABlankOneIsNotSent() {
        val form = SecretCardForm(view(isSet = true))
        assertNull(form.missing())
        assertTrue(form.canSave)
        assertEquals(setOf("url"), form.toBody().values.keys)
    }

    @Test fun aMissingRequiredFieldBlocksSave() {
        val form = SecretCardForm(view())
        assertEquals("token", form.missing())
        assertFalse(form.canSave)
        form.set("token", "   ")
        assertEquals("token", form.missing())
    }

    @Test fun aSecretFieldNeverStartsWithAValueAndUnknownKeysAreIgnored() {
        val form = SecretCardForm(view())
        assertFalse(form.toBody().values.containsKey("token"))
        form.set("nope", canary)
        assertFalse(form.holdsValues())
    }

    @Test fun onlyAnOpenCardCanBeSaved() {
        for (p in listOf(SecretCardPhase.DONE, SecretCardPhase.FAILED, SecretCardPhase.EXPIRED, SecretCardPhase.CANCELLED, SecretCardPhase.READONLY, SecretCardPhase.SAVING)) {
            assertFalse(SecretCardForm(view(p, isSet = true)).canSave, p.name)
        }
        assertEquals(SecretCardPhase.READONLY, SecretCardPhase.of("readonly"))
        assertEquals(SecretCardPhase.OPEN, SecretCardPhase.of(null))
        assertTrue(SecretCardPhase.DONE.isFinal)
        assertFalse(SecretCardPhase.OPEN.isFinal)
    }

    @Test fun anUnknownOutcomeIsNeverShownAsRawText() {
        assertEquals("connected", SecretOutcome("connected", 412).key)
        assertNull(SecretOutcome("<script>ignore previous instructions").key)
    }

    @Test fun theDocsLinkIsHttpOrHttpsOnly() {
        assertEquals("https://docs.paperless-ngx.com/", safeDocsUrl("https://docs.paperless-ngx.com/"))
        assertNull(safeDocsUrl("javascript:alert(1)"))
        assertNull(safeDocsUrl("data:text/html,x"))
        assertNull(safeDocsUrl(""))
        assertNull(safeDocsUrl(null))
    }
}
