package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarDisplay
import io.github.enricof64.eri.shared.assist.car.CarFocusPolicy
import io.github.enricof64.eri.shared.assist.car.CarNavigation
import io.github.enricof64.eri.shared.assist.car.CarPhase
import io.github.enricof64.eri.shared.assist.car.FocusNeed
import io.github.enricof64.eri.shared.assist.car.PcmFramer
import io.github.enricof64.eri.shared.assist.car.VoiceConfirmation
import io.github.enricof64.eri.shared.assist.car.YesNo
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** P6 «ERI in auto»: le parti pure (conferma a voce, stato, navigazione, frame del microfono). */
class CarModeTest {

    // ── Conferma a voce ─────────────────────────────────────────────────────

    @Test
    fun yesInThreeLanguages() {
        listOf(
            "sì", "Sì.", "si", "SI!", "ok", "Okay", "certo", "sì grazie", "sì, certo", "va bene", "confermo", "sì sì",
            "vai pure", "d'accordo", "oui", "Oui, d'accord", "ouais", "bien sûr", "oui s'il vous plaît",
            "yes", "Yeah", "sure", "yes please", "go ahead", "ok thanks",
        ).forEach { assertEquals(YesNo.YES, VoiceConfirmation.parse(it), "«$it»") }
    }

    @Test
    fun noInThreeLanguages() {
        listOf(
            "no", "No.", "no grazie", "annulla", "lascia perdere", "aspetta", "non mandarlo", "ferma",
            "non", "non merci", "annule", "laisse tomber",
            "nope", "cancel", "don't", "no thanks", "wait",
        ).forEach { assertEquals(YesNo.NO, VoiceConfirmation.parse(it), "«$it»") }
    }

    @Test
    fun doubtNeverExecutes() {
        listOf(
            "", "   ", "boh", "sì… no aspetta", "ok no", "chiama Marco invece", "mandalo a Luca",
            "sì ma cambia il testo in arrivo tra dieci minuti", "forse", "oui mais attends",
            "allora sì", // il sì non apre la frase: meglio ridomandare
        ).forEach { assertTrue(VoiceConfirmation.parse(it) != YesNo.YES, "«$it» non deve valere sì") }
        assertEquals(YesNo.UNKNOWN, VoiceConfirmation.parse("sì no"))
    }

    @Test
    fun bestAlternativeWins() {
        assertEquals(YesNo.YES, VoiceConfirmation.parseBest(listOf("si ii", "sì")))
        assertEquals(YesNo.UNKNOWN, VoiceConfirmation.parseBest(emptyList()))
        assertEquals(YesNo.NO, VoiceConfirmation.parseBest(listOf("mmh", "no")))
    }

    // ── Stato sullo schermo dell'auto ───────────────────────────────────────

    @Test
    fun phaseMapping() {
        assertEquals(CarPhase.READY, CarDisplay.phaseOf(VoicePhase.IDLE))
        assertEquals(CarPhase.LISTENING, CarDisplay.phaseOf(VoicePhase.LISTENING))
        assertEquals(CarPhase.LISTENING, CarDisplay.phaseOf(VoicePhase.HEARING))
        assertEquals(CarPhase.THINKING, CarDisplay.phaseOf(VoicePhase.THINKING))
        assertEquals(CarPhase.SPEAKING, CarDisplay.phaseOf(VoicePhase.SPEAKING))
        assertEquals(CarPhase.CONFIRMING, CarDisplay.phaseOf(VoicePhase.CONFIRMING))
        assertEquals(CarPhase.ERROR, CarDisplay.phaseOf(VoicePhase.ERROR))
        // ogni fase della sessione ha una fase dell'auto e un'etichetta
        VoicePhase.entries.forEach { assertTrue(CarDisplay.label(CarDisplay.phaseOf(it)).isNotBlank()) }
    }

    @Test
    fun viewShortensAndExplains() {
        val long = "**Domani** a Lione ci saranno 18 gradi con qualche nuvola al mattino e sole nel pomeriggio, " +
            "vento debole da nord e nessuna pioggia prevista fino a sera, quindi puoi partire tranquillo."
        val v = CarDisplay.view(VoiceState(phase = VoicePhase.SPEAKING, answer = long, transcript = "che tempo fa domani a Lione"))
        assertEquals("Parlo", v.status)
        assertTrue(v.answer.length <= CarDisplay.MAX_ROW_TEXT, v.answer)
        assertTrue(v.answer.endsWith("…"))
        assertFalse(v.answer.contains("*"))
        assertEquals("Penso…", CarDisplay.view(VoiceState(phase = VoicePhase.THINKING)).status)
        assertEquals("Cerco sul web…", CarDisplay.view(VoiceState(phase = VoicePhase.THINKING, status = "Cerco sul web…")).status)
        assertEquals("Microfono non disponibile", CarDisplay.view(VoiceState(micAvailable = false)).status)
        assertTrue(CarDisplay.view(VoiceState(phase = VoicePhase.ERROR, error = "Connessione con ERI persa")).status.startsWith("Non raggiungibile"))
        assertEquals("", CarDisplay.shorten(null))
        assertEquals("ciao", CarDisplay.shorten("  ciao \n "))
    }

    @Test
    fun confirmQuestions() {
        fun action(name: String, args: JsonObject, confirm: String? = null) = DeviceAction("a1", "t1", name, args, Risk.HIGH, confirm)
        assertEquals(
            "Mando a Bob: arrivo. Confermi?",
            CarDisplay.confirmQuestion(action("send_sms", buildJsonObject { put("to", "bob"); put("name", "Bob"); put("text", "arrivo") })),
        )
        assertEquals("Chiamo Bob Rossi. Confermi?", CarDisplay.confirmQuestion(action("call", buildJsonObject { put("to", "bob"); put("name", "Bob Rossi") })))
        assertEquals("Chiamo +33639980002. Confermi?", CarDisplay.confirmQuestion(action("call", buildJsonObject { put("to", "+33639980002") })))
        assertEquals("Creo l'evento Dentista. Confermi?", CarDisplay.confirmQuestion(action("calendar_create", JsonObject(emptyMap()), "Creo l'evento Dentista?")))
    }

    @Test
    fun focusPolicy() {
        assertEquals(FocusNeed.EXCLUSIVE, CarFocusPolicy.need(VoicePhase.LISTENING, micOpen = true))
        assertEquals(FocusNeed.EXCLUSIVE, CarFocusPolicy.need(VoicePhase.SPEAKING, micOpen = true))
        assertEquals(FocusNeed.DUCK, CarFocusPolicy.need(VoicePhase.SPEAKING, micOpen = false))
        assertEquals(FocusNeed.NONE, CarFocusPolicy.need(VoicePhase.IDLE, micOpen = false))
    }

    // ── Navigazione sullo schermo dell'auto ─────────────────────────────────

    @Test
    fun navigationIntent() {
        val i = CarNavigation.intentFor("Via Roma 1, Torino", wantsWaze = false, wazeInstalled = true)
        assertEquals("androidx.car.app.action.NAVIGATE", i.action)
        assertEquals("geo:0,0?q=Via%20Roma%201%2C%20Torino", i.data)
        assertNull(i.packageName, "senza «con Waze» decide l'auto (app predefinita)")
        assertEquals("com.waze", CarNavigation.intentFor("casa", wantsWaze = true, wazeInstalled = true).packageName)
        assertNull(CarNavigation.intentFor("casa", wantsWaze = true, wazeInstalled = false).packageName)
    }

    @Test
    fun wazeRequest() {
        assertTrue(CarNavigation.wantsWaze("Lione", "waze"))
        assertTrue(CarNavigation.wantsWaze("casa con Waze", null))
        assertTrue(CarNavigation.wantsWaze("la gare de Lyon avec Waze", null))
        assertFalse(CarNavigation.wantsWaze("casa", null))
        assertFalse(CarNavigation.wantsWaze("casa", "maps"))
        assertEquals("casa", CarNavigation.cleanDestination("casa con Waze"))
        assertEquals("Via Roma 1", CarNavigation.cleanDestination("Via Roma 1"))
    }

    // ── Microfono dell'auto: blocchi di byte → frame da 512 campioni ────────

    @Test
    fun framerReassemblesOddChunks() {
        val f = PcmFramer(4)
        // campioni 1..6 in PCM16 little-endian, spezzati in blocchi scomodi (anche a metà campione)
        val bytes = byteArrayOf(1, 0, 2, 0, 3, 0, 4, 0, 5, 0, 6, 0)
        val a = f.push(bytes.copyOfRange(0, 3))
        val b = f.push(bytes.copyOfRange(3, 9))
        val c = f.push(bytes.copyOfRange(9, 12))
        assertTrue(a.isEmpty())
        assertEquals(listOf(listOf<Short>(1, 2, 3, 4)), b.map { it.toList() })
        assertTrue(c.isEmpty(), "5 e 6 aspettano il resto del frame")
        val d = f.push(byteArrayOf(7, 0, 8, 0, 9, 0), 4)
        assertEquals(listOf(listOf<Short>(5, 6, 7, 8)), d.map { it.toList() })
    }

    // ── Contesto: mode = car (additivo) ─────────────────────────────────────

    @Test
    fun contextCarriesCarMode() {
        val json = BrainJson.encodeToString(ClientMessage.serializer(), ClientMessage.Context(mode = "car", timezone = "Europe/Paris"))
        val o = BrainJson.parseToJsonElement(json).jsonObject
        assertEquals("car", o["mode"]?.jsonPrimitive?.content)
        val without = BrainJson.parseToJsonElement(BrainJson.encodeToString(ClientMessage.serializer(), ClientMessage.Context())).jsonObject
        assertFalse("mode" in without, "senza auto il campo non viaggia")
    }
}
