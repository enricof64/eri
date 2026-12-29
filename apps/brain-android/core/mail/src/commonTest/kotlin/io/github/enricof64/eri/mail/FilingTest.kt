// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «Save in ERI Files»: the wire shapes and the steps (propose, choose, tap, undo). Nothing is saved until a tap. Invented data only. */
class FilingTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, status, json) }))

    @Test fun proposingIsAPostOfNothingAndTheCardsAreRead() = runTest {
        val p = api("""{"items":[{"id":"p1","state":"proposed","nonce":"n1","attachment":{"id":"a1","name":"policy.pdf","size":10,"mime":"application/pdf"},"suggestions":[{"uid":"d-ins","space":"erin-docs","path":["Housing","Home insurance"],"label":"erin-docs / Housing / Home insurance","confidence":0.9,"reason":"insurance"}],"sensitive":"none"}],"skipped":[{"id":"a2","reason":"small_image"}]}""")
            .filingPropose("home", "i:1")!!
        assertEquals(HttpMethod.Post, seen.single().method); assertEquals("{}", bodies.single())
        assertEquals("/v1/mail/mailboxes/home/messages/i:1/filing", seen.single().url.encodedPath.replace("%3A", ":"))
        assertEquals("d-ins", p.items.single().suggestions.single().uid); assertEquals(1, p.skipped.size)
    }

    @Test fun approvingSendsTheNonceAndEitherAFolderOrToSortNeverBoth() = runTest {
        val a = api("""{"id":"p1","state":"saved","nonce":"n1","attachment":{"id":"a1"},"saved":{"id":"f1","name":"policy.pdf","space":"erin-docs","folder":"d-ins","at":1,"to_sort":false}}""")
        assertEquals("f1", a.filingApprove("home", "p1", "n1", "d-ins", false).saved!!.id)
        assertEquals("""{"nonce":"n1","folder":"d-ins"}""", bodies.last())
        a.filingApprove("home", "p1", "n1", "d-ins", true)
        assertEquals("""{"nonce":"n1","to_sort":true}""", bodies.last())
        assertEquals("/v1/mail/mailboxes/home/filing/p1/approve", seen.last().url.encodedPath)
    }

    @Test fun availabilityIsFalseWhenTheServerRefusesOrDoesNotKnowTheRoute() = runTest {
        assertEquals(true, api("""{"available":true}""").filingAvailable())
        assertEquals(false, api("""{"error":{"code":"mail.filing_off"}}""", HttpStatusCode.Conflict).filingAvailable())
    }

    private fun TestScope.ctl(f: FakeMailBackend) = FilingController(f, this)

    @Test fun nothingIsSavedUntilTheTapAndTheSuggestionIsPreselected() = runTest {
        val f = FakeMailBackend(seed = false); val c = ctl(f)
        c.open("home", "m1"); advanceUntilIdle()
        val ready = assertIs<FilingUi.Ready>(c.state.value["m1"])
        assertEquals(2, ready.rows.size); assertEquals("f-ins", ready.rows[0].choice.folder)
        assertTrue(f.filingApprovals.isEmpty())
        c.save("m1", "a1"); advanceUntilIdle()
        assertEquals(listOf<Triple<String, String?, Boolean>>(Triple("p-a1", "f-ins", false)), f.filingApprovals.toList())
        val rows = (c.state.value["m1"] as FilingUi.Ready).rows
        assertTrue(rows[0].saved); assertEquals(FilingRowStatus.Idle, rows[1].status)
    }

    @Test fun saveAllSavesEachRowWhereItsRowSaysAndNoSuggestionMeansToSort() = runTest {
        val f = FakeMailBackend(seed = false); f.filingSuggestions = emptyList(); val c = ctl(f)
        c.open("home", "m1"); advanceUntilIdle()
        assertTrue((c.state.value["m1"] as FilingUi.Ready).rows.all { it.choice.toSort })
        c.choose("m1", "a2", FilingChoice(folder = "d-health", label = "Health"))
        c.saveAll("m1"); advanceUntilIdle()
        assertEquals(listOf<Triple<String, String?, Boolean>>(Triple("p-a1", null, true), Triple("p-a2", "d-health", false)), f.filingApprovals.toList())
        assertTrue((c.state.value["m1"] as FilingUi.Ready).rows.all { it.saved })
        c.saveAll("m1"); advanceUntilIdle()
        assertEquals(2, f.filingApprovals.size, "a saved row is never saved twice")
    }

    @Test fun undoBringsTheRowBackAndAFailureKeepsTheChoiceAndSaysWhy() = runTest {
        val f = FakeMailBackend(seed = false); val c = ctl(f)
        c.open("home", "m1"); advanceUntilIdle()
        c.save("m1", "a1"); advanceUntilIdle(); c.undo("m1", "a1"); advanceUntilIdle()
        assertEquals(listOf("p-a1"), f.filingUndos)
        assertEquals(FilingRowStatus.Idle, (c.state.value["m1"] as FilingUi.Ready).rows[0].status)
        f.filingFail = MailError(MailErrorKind.REFUSED, "mail.attachment_blocked")
        c.save("m1", "a1"); advanceUntilIdle()
        val r = (c.state.value["m1"] as FilingUi.Ready).rows[0]
        assertEquals(FilingRowStatus.Failed("mail.attachment_blocked"), r.status); assertEquals("f-ins", r.choice.folder)
    }

    @Test fun whenTheServerHasItOffTheSheetSaysSoAndClosingForgets() = runTest {
        val f = FakeMailBackend(seed = false); f.filingFail = MailError(MailErrorKind.REFUSED, "mail.filing_off"); val c = ctl(f)
        c.open("home", "m1"); advanceUntilIdle()
        assertEquals(FilingUi.Failed("mail.filing_off"), c.state.value["m1"])
        c.close("m1"); assertNull(c.state.value["m1"])
    }
}
