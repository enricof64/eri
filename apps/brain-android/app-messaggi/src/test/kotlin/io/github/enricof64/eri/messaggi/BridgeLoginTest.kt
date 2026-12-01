// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.BridgeLoginProblem
import io.github.enricof64.eri.messaggi.ui.BridgeLoginUi
import io.github.enricof64.eri.messaggi.ui.BridgesUi
import io.github.enricof64.eri.messaggi.ui.bridgeLoginProblemFor
import io.github.enricof64.eri.messaggi.ui.bridgeLoginUiFor
import io.github.enricof64.eri.messaggi.ui.hasRequiredCookies
import io.github.enricof64.eri.messaggi.ui.isBridgeExpired
import io.github.enricof64.eri.messaggi.ui.offeredLoginMethods
import io.github.enricof64.eri.shared.model.BridgeInfo
import io.github.enricof64.eri.shared.model.BridgeList
import io.github.enricof64.eri.shared.model.BridgeLoginStep
import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Guided bridge login (SPEC §721): what the server's step becomes on screen, the banner rule and the cookie gate.
 * All values are invented; the server shapes follow `bridge_provisioning.py`. */
class BridgeLoginTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test fun decodesTheBridgeListAndToleratesMissingFields() {
        val l = json.decodeFromString(
            BridgeList.serializer(),
            """{"bridges":[{"id":"instagram","name":"Instagram","status":"expired","reason":"BAD_CREDENTIALS","account":"alice.example","login_methods":["cookies","password","android"],"can_logout":true,"x":1}]}""",
        )
        val b = l.bridges.single()
        assertEquals("expired", b.status)
        assertEquals("alice.example", b.account)
        assertEquals(listOf("cookies", "password", "android"), b.loginMethods)
        assertEquals(emptyList(), json.decodeFromString(BridgeList.serializer(), "{}").bridges)
        assertEquals("unknown", json.decodeFromString(BridgeInfo.serializer(), "{}").status)
    }

    @Test fun anInputStepAsksItsFieldsAndA2faStepIsJustAnotherInput() {
        val step = json.decodeFromString(
            BridgeLoginStep.serializer(),
            """{"flow":"f1","step":"input","instructions":"Enter your login","fields":[{"id":"username","kind":"username","label":"Username"},{"id":"password","kind":"password"}]}""",
        )
        val ui = bridgeLoginUiFor(step) as BridgeLoginUi.Input
        assertEquals(listOf("username", "password"), ui.fields.map { it.id })
        assertTrue(ui.fields.all { it.required })
        val code = bridgeLoginUiFor(BridgeLoginStep(step = "input", fields = listOf(io.github.enricof64.eri.shared.model.BridgeLoginField("verification_code", "2fa_code"))))
        assertEquals("2fa_code", (code as BridgeLoginUi.Input).fields.single().kind)
    }

    @Test fun aCookiesStepNamesOnlyTheRequiredCookies() {
        val step = json.decodeFromString(
            BridgeLoginStep.serializer(),
            """{"flow":"f1","step":"cookies","login_url":"https://www.instagram.com/accounts/login/","user_agent":"UA/1","fields":[{"id":"sessionid","required":true},{"id":"mid","required":false}]}""",
        )
        val ui = bridgeLoginUiFor(step) as BridgeLoginUi.Cookies
        assertEquals(listOf("sessionid"), ui.required)
        assertEquals("UA/1", ui.userAgent)
    }

    @Test fun waitDoneAndPendingSteps() {
        assertEquals(BridgeLoginUi.Waiting("nothing", "", "Approve in the app"), bridgeLoginUiFor(BridgeLoginStep(step = "wait", display = "nothing", instructions = "Approve in the app")))
        assertEquals(BridgeLoginUi.Done, bridgeLoginUiFor(BridgeLoginStep(step = "done")))
        assertNull(bridgeLoginUiFor(BridgeLoginStep(step = "pending")))
        assertNull(bridgeLoginUiFor(BridgeLoginStep(step = "something-new")))
    }

    @Test fun cookieGateWantsEveryNameAndMatchesWholeNames() {
        val header = "csrftoken=a; mid=b; sessionid=c; ds_user_id=d; ig_did=e"
        assertTrue(hasRequiredCookies(header, emptyList()))
        assertTrue(hasRequiredCookies(header, listOf("sessionid", "mid")))
        assertFalse(hasRequiredCookies("csrftoken=a; xsessionid=c; ds_user_id=d", emptyList()))
        assertFalse(hasRequiredCookies("", emptyList()))
    }

    @Test fun problemsComeFromTheStableCodes() {
        assertEquals(BridgeLoginProblem.Network, bridgeLoginProblemFor("anything", network = true))
        assertEquals(BridgeLoginProblem.Rejected, bridgeLoginProblemFor("login.rejected"))
        assertEquals(BridgeLoginProblem.Expired, bridgeLoginProblemFor("login.timeout"))
        assertEquals(BridgeLoginProblem.Expired, bridgeLoginProblemFor("login.unknown_flow"))
        assertEquals(BridgeLoginProblem.BridgeUnavailable, bridgeLoginProblemFor("bridge.unreachable"))
        assertEquals(BridgeLoginProblem.FieldsMissing, bridgeLoginProblemFor("login.fields_missing"))
        assertEquals(BridgeLoginProblem.Other, bridgeLoginProblemFor(null))
    }

    @Test fun onlyAConfirmedExpiredLinkRaisesTheBanner() {
        fun b(status: String) = BridgeInfo(id = "instagram", status = status, loginMethods = listOf("cookies", "password"))
        assertTrue(isBridgeExpired(b("expired")))
        for (s in listOf("connected", "not_linked", "unknown", "future")) assertFalse(isBridgeExpired(b(s)), s)
        assertFalse(isBridgeExpired(null))
        assertEquals(listOf("instagram"), BridgesUi(listOf(b("expired"))).expired.map { it.id })
        assertTrue(BridgesUi(listOf(b("connected"))).expired.isEmpty())
    }

    @Test fun googleMessagesAndBridgesWithoutAMethodAreNotManagedHere() {
        val items = listOf(
            BridgeInfo(id = "gmessages", status = "expired", loginMethods = listOf("relink")),
            BridgeInfo(id = "other", status = "expired", loginMethods = emptyList()),
            BridgeInfo(id = "instagram", status = "not_linked", loginMethods = listOf("android")),
        )
        assertEquals(listOf("instagram"), BridgesUi(items).manageable.map { it.id })
        assertTrue(BridgesUi().manageable.isEmpty())
    }

    @Test fun methodsOfferedAreWebFirstAndOnePasswordFlow() {
        assertEquals(listOf("cookies", "password"), offeredLoginMethods(listOf("cookies", "password", "android")))
        assertEquals(listOf("cookies", "android"), offeredLoginMethods(listOf("android", "cookies")))
        assertEquals(listOf("password"), offeredLoginMethods(listOf("password")))
        assertTrue(offeredLoginMethods(listOf("relink")).isEmpty())
    }
}
