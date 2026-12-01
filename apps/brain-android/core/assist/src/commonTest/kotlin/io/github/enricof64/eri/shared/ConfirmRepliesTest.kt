// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.voice.ConfirmReplies
import io.github.enricof64.eri.shared.assist.voice.ConfirmReply
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §82: what a spoken answer to «Confermi?» means, and what ERI says. Fictional names. */
class ConfirmRepliesTest {
    private fun p(vararg h: String, editable: Boolean = true) = ConfirmReplies.parse(h.toList(), editable)

    @Test fun yesAndNo() {
        for (y in listOf("sì", "conferma", "manda", "vai", "esegui", "ok grazie", "sì, mandalo")) assertEquals(ConfirmReply.Yes, p(y), y)
        for (n in listOf("no", "annulla", "lascia stare", "no grazie", "aspetta")) assertEquals(ConfirmReply.No, p(n), n)
        // in doubt nothing runs: another person, mixed answers, a long sentence
        for (u in listOf("manda a Marco", "sì no aspetta", "chiama Marco invece", "", "boh")) assertEquals(ConfirmReply.Unknown, p(u), u)
        // the first clear alternative of the recogniser wins
        assertEquals(ConfirmReply.Yes, p("boh", "sì"))
    }

    @Test fun editTheText() {
        assertEquals(ConfirmReply.Edit("arrivo tra 5 minuti"), p("cambia il testo in arrivo tra 5 minuti"))
        assertEquals(ConfirmReply.Edit("ci vediamo domani"), p("Modifica il messaggio: ci vediamo domani."))
        assertEquals(ConfirmReply.Edit("sono in ritardo"), p("scrivi invece sono in ritardo"))
        assertEquals(ConfirmReply.Edit("on my way"), p("change the text to on my way"))
        // a call has no text to edit: the sentence is not a yes either
        assertEquals(ConfirmReply.Unknown, p("cambia il testo in ciao", editable = false))
    }

    @Test fun theQuestionSaysWhatHappensAndWhichNumber() {
        fun action(name: String, vararg kv: Pair<String, String>) = DeviceAction(
            id = "a", name = name, risk = Risk.HIGH, args = buildJsonObject { kv.forEach { (k, v) -> put(k, v) } },
        )
        assertEquals("Mando a Bob: test. Confermi?", CarDisplay.confirmQuestion(action("send_sms", "name" to "Bob", "text" to "test")))
        // two numbers: the phone picked the mobile one and says so
        assertEquals("Mando a Bob, numero cellulare: test. Confermi?",
            CarDisplay.confirmQuestion(action("send_sms", "name" to "Bob", "text" to "test", "number_label" to "Cellulare", "numbers_count" to "2")))
        assertEquals("Chiamo Bob, numero lavoro. Confermi?",
            CarDisplay.confirmQuestion(action("call", "name" to "Bob", "number_label" to "Lavoro", "numbers_count" to "2")))
        // one number: no label read out
        assertEquals("Chiamo Bob. Confermi?", CarDisplay.confirmQuestion(action("call", "name" to "Bob", "number_label" to "Casa")))
    }
}
