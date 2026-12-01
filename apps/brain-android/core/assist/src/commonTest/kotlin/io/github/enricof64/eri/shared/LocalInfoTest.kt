// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.CivilDate
import io.github.enricof64.eri.shared.assist.local.LocalAnswers
import io.github.enricof64.eri.shared.assist.local.LocalAssistant
import io.github.enricof64.eri.shared.assist.local.LocalFirst
import io.github.enricof64.eri.shared.assist.local.LocalInfoRules
import io.github.enricof64.eri.shared.assist.local.LocalInfoRunner
import io.github.enricof64.eri.shared.assist.local.LocalModel
import io.github.enricof64.eri.shared.assist.local.LocalModelRequest
import io.github.enricof64.eri.shared.assist.local.LocalOfflineBrain
import io.github.enricof64.eri.shared.assist.local.LocalPrompt
import io.github.enricof64.eri.shared.assist.local.OfflineQueue
import io.github.enricof64.eri.shared.assist.local.RouteInput
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.local.TierRouter
import io.github.enricof64.eri.shared.assist.local.TurnOrigin
import io.github.enricof64.eri.shared.assist.voice.offline.ActionOutcome
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineReplySink
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineTurn
import io.github.enricof64.eri.shared.assist.voice.offline.RouteReason
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * L'Assist senza server sa rispondere da solo alle domande che il telefono può
 * leggere (11/10: «che tempo fa?» offline finiva in coda, o il modello locale
 * diceva «sono offline, non ho accesso»).
 */
class LocalInfoTest {

    private fun json(s: String) = BrainJson.parseToJsonElement(s).jsonObject

    /** Uno strumento finto che risponde sempre con [result] e ricorda gli argomenti. */
    private class Canned(override val name: String, val result: JsonElement, override val risk: Risk = Risk.LOW) : DeviceTool {
        var lastArgs: JsonObject? = null
        var runs = 0
        override val description = name
        override val parameters = buildJsonObject { put("type", "object") }
        override suspend fun execute(args: JsonObject): DeviceToolResult { runs++; lastArgs = args; return DeviceToolResult.ok(result) }
    }

    private class Model(var reply: String) : LocalModel {
        var calls = 0
        var last: LocalModelRequest? = null
        override val ready = true
        override suspend fun generate(request: LocalModelRequest): String { calls++; last = request; return reply }
    }

    private val weatherResult = json(
        """{"place":"Milano","source":"live","day_offset":1,"current":{"temp":14.2,"code":3},
           "days":[{"date":"2026-10-11","code":3,"min":9,"max":16,"rain_pct":10},
                   {"date":"2026-10-12","code":61,"min":8.4,"max":13.6,"rain_pct":80}]}""",
    )

    // ── Regole ──────────────────────────────────────────────────────────────

    @Test fun weatherQuestionsAreRecognised() {
        val m = LocalInfoRules.match("Che tempo fa domani a Milano?")!!
        assertEquals("info:weather", m.rule)
        assertEquals("weather", m.tool)
        assertEquals("Milano", m.args.string("location"))
        assertEquals(1, m.args.int("day_offset"))
        listOf("che tempo fa?", "piove?", "Pioverà oggi?", "com'è il meteo", "mi serve l'ombrello?", "previsioni per il weekend",
            "quanti gradi ci sono fuori?", "what's the weather like").forEach {
            assertEquals("weather", LocalInfoRules.match(it)?.tool, it)
        }
        assertNull(LocalInfoRules.match("che tempo fa?")!!.args.string("location"))
        assertEquals(5, LocalInfoRules.match("che tempo farà venerdì a Torino")!!.args.int("weekday"))
        assertEquals("Torino", LocalInfoRules.match("che tempo farà venerdì a Torino")!!.args.string("location"))
        // non meteo: la casa (Home Assistant) e le cose composte
        assertNull(LocalInfoRules.match("che temperatura c'è in salotto?"))
        assertNull(LocalInfoRules.match("ricordami di prendere l'ombrello se piove"))
    }

    @Test fun otherQuestionsAreRecognised() {
        fun tool(t: String) = LocalInfoRules.match(t)?.tool
        assertEquals("now", tool("che ore sono?"))
        assertEquals("date", LocalInfoRules.match("che giorno è oggi?")!!.args.string("what"))
        assertEquals("device_status", tool("quanta batteria ho?"))
        assertEquals("battery", LocalInfoRules.match("batteria")!!.args.string("what"))
        assertEquals("network", LocalInfoRules.match("sono connesso a internet?")!!.args.string("what"))
        assertEquals("next_alarm", tool("a che ora suona la sveglia?"))
        assertEquals("next_alarm", tool("ho messo la sveglia per domani?"))
        assertEquals("calendar_events", tool("che impegni ho domani?"))
        assertEquals("calendar_events", tool("cosa ho in agenda oggi"))
        assertEquals(1, LocalInfoRules.match("cosa ho domani?")!!.args.int("day_offset"))
        assertEquals(7, LocalInfoRules.match("cosa ho in agenda questa settimana")!!.args.int("days"))
        assertEquals("read_notifications", tool("leggimi le notifiche"))
        assertEquals("whatsapp", LocalInfoRules.match("ho notifiche di whatsapp?")!!.args.string("app"))
        // comandi, ricerche e dati del server: non sono domande informative del telefono
        listOf(
            "metti la sveglia alle 7", "metti in agenda la cena di venerdì", "attiva il risparmio batteria",
            "cerca su internet la carbonara", "cosa ho fatto ieri?", "quando è l'appuntamento dal dentista?",
            "spegni le notifiche", "chi è Marco?", "quanto fa 17 per 23?", "accendi la torcia", "Ciao",
        ).forEach { assertNull(LocalInfoRules.match(it), it) }
    }

    @Test fun relativeDaysAreResolvedFromLocalTime() {
        assertEquals(7, CivilDate.weekday(2026, 10, 11)) // domenica
        assertEquals(4, CivilDate.weekday(1970, 1, 1))
        assertEquals(Triple(2026, 11, 1), CivilDate.plusDays(2026, 10, 31, 1))
        assertEquals(Triple(2027, 1, 1), CivilDate.plusDays(2026, 12, 31, 1))
        val now = "2026-10-11T15:00:00+02:00"
        val cal = LocalInfoRules.resolve(LocalInfoRules.match("che impegni ho venerdì?")!!, now)
        assertEquals("2026-10-16", cal.string("from"))
        assertEquals("2026-10-16", cal.string("to"))
        val week = LocalInfoRules.resolve(LocalInfoRules.match("cosa ho in agenda questa settimana")!!, now)
        assertEquals("2026-10-11", week.string("from")); assertEquals("2026-10-17", week.string("to"))
        assertEquals(5, LocalInfoRules.resolve(LocalInfoRules.match("piove venerdì?")!!, now).int("day_offset"))
    }

    // ── Router ──────────────────────────────────────────────────────────────

    @Test fun withoutServerTheyAreTier0EvenWithoutModel() {
        for (model in listOf(true, false)) {
            val d = TierRouter.route(RouteInput("che tempo fa?", online = false, localModelReady = model))
            assertEquals(Tier.RULES, d.tier)
            assertFalse(d.deferred)
            assertEquals("offline:info:weather", d.reason)
        }
        // col server raggiungibile risponde il server (sa la casa, le memorie, CalDAV)
        assertEquals(Tier.CLOUD, TierRouter.route(RouteInput("che tempo fa?", online = true, localModelReady = true)).tier)
        // dati del telefono in forma libera: il modello locale con gli strumenti, non la coda
        val b = TierRouter.route(RouteInput("quando è il compleanno di Marco?", online = false, localModelReady = true))
        assertEquals(Tier.LOCAL_MODEL, b.tier); assertFalse(b.deferred)
        assertEquals("offline:dati_telefono", b.reason)
        // le memorie restano del server
        assertTrue(TierRouter.route(RouteInput("cosa ho fatto ieri?", online = false, localModelReady = true)).deferred)
    }

    // ── Esecuzione ──────────────────────────────────────────────────────────

    @Test fun offlineWeatherIsAnsweredOnThePhone() = runTest {
        val weather = Canned("weather", weatherResult)
        val queue = OfflineQueue(MemoryKv())
        val lf = LocalFirst(
            LocalAssistant(DeviceAgent(emptyList()), model = null, localTime = { "2026-10-11T15:00:00+02:00" }, info = DeviceAgent(listOf(weather))),
            online = { false }, queue = queue,
        )
        val r = lf.handle("che tempo fa domani a Milano?", TurnOrigin.TYPED, null)!!
        assertEquals(Tier.RULES, r.tier)
        assertFalse(r.deferred)
        assertEquals("Domani a Milano: pioggia debole, fra 8° e 14°, pioggia probabile (80%).", r.text)
        assertEquals("Milano", weather.lastArgs?.string("location"))
        assertEquals(1, weather.lastArgs?.int("day_offset"))
        assertTrue(queue.all().isEmpty())
        assertFalse(r.text.contains("non ho accesso"))
    }

    @Test fun withoutTheToolItIsStillQueued() = runTest {
        val queue = OfflineQueue(MemoryKv())
        val lf = LocalFirst(LocalAssistant(DeviceAgent(emptyList()), null), online = { false }, queue = queue)
        val r = lf.handle("che tempo fa?", TurnOrigin.TYPED, null)!!
        assertTrue(r.deferred)
        assertEquals(1, queue.all().size)
    }

    @Test fun calendarResultIsSpokenNotJustDone() = runTest {
        val cal = Canned(
            "calendar_events",
            json("""{"events":[{"title":"Dentista","start":"2026-10-12T09:30:00+02:00","end":"2026-10-12T10:30:00+02:00","location":"Springfield"},
                              {"title":"Ferie","start":"2026-10-12","end":"2026-10-13","all_day":true}]}"""),
        )
        val lf = LocalFirst(LocalAssistant(DeviceAgent(listOf(cal)), null, localTime = { "2026-10-11T15:00:00+02:00" }), online = { false })
        val r = lf.handle("che impegni ho domani?", TurnOrigin.TYPED, null)!!
        assertEquals("Domani hai 2 impegni: alle 9:30 Dentista (Springfield); tutto il giorno Ferie.", r.text)
        assertEquals("2026-10-12", cal.lastArgs?.string("from"))

        // e se lo sceglie il modello locale, la risposta è il risultato, non «Fatto»
        val model = Model("""{"kind":"tool","tool":"calendar_events","args":{"from":"2026-10-12","to":"2026-10-12"},"say":"Fatto","confidence":"high"}""")
        val lf2 = LocalFirst(LocalAssistant(DeviceAgent(listOf(cal)), model), online = { false })
        val r2 = lf2.handle("quando ho la riunione con Marco?", TurnOrigin.TYPED, null)!!
        assertEquals(Tier.LOCAL_MODEL, r2.tier)
        assertTrue(r2.text.startsWith("Nel periodo richiesto hai 2 impegni"), r2.text)
    }

    @Test fun modelSeesPhoneOnlyToolsAndIsToldToUseThem() = runTest {
        val model = Model("""{"kind":"tool","tool":"device_status","args":{"what":"battery"},"confidence":"high"}""")
        val status = Canned("device_status", json("""{"what":"battery","battery":{"level":54,"charging":true},"network":{"type":"wifi","internet":true,"server":false}}"""))
        val lf = LocalFirst(LocalAssistant(DeviceAgent(emptyList()), model, info = DeviceAgent(listOf(status))), online = { false })
        val r = lf.handle("mi dici come sto messo a energia?", TurnOrigin.TYPED, null)!!
        assertEquals("La batteria è al 54%, in carica.", r.text)
        assertTrue(model.last!!.jsonSchema.contains("device_status"))
        val sys = LocalPrompt.system(PhoneTools.ORDER.map { it.spec() }, online = false)
        assertTrue(sys.contains("non dire mai che non hai accesso"), sys)
        assertFalse(sys.contains("notizie o meteo"), sys)
        assertTrue(sys.length < 3_000)
    }

    @Test fun offlineVoiceBrainUsesThePhoneOnlyTools() = runTest {
        val weather = Canned("weather", weatherResult)
        val brain = LocalOfflineBrain(agent = { DeviceAgent(emptyList()) }, model = null, info = { DeviceAgent(listOf(weather)) })
        val said = StringBuilder()
        val sink = object : OfflineReplySink {
            override suspend fun delta(text: String) { said.append(text) }
            override suspend fun status(text: String) {}
            override suspend fun deviceAction(name: String, args: JsonObject, risk: Risk, confirmText: String?) = ActionOutcome(true, JsonPrimitive("ok"))
            override fun expectFollowup(value: Boolean) {}
            override fun engine(name: String) {}
        }
        brain.reply(OfflineTurn("t1", "che tempo fa domani a Milano?", VoiceLang.IT, RouteReason.NO_NETWORK), sink)
        assertTrue(said.startsWith("Domani a Milano"), said.toString())
        assertEquals(1, weather.runs)
    }

    @Test fun chatFactsRunner() = runTest {
        val runner = LocalInfoRunner(run = { _, _ -> DeviceToolResult.ok(weatherResult) }, localTime = { null })
        assertNotNull(runner.answer("che tempo fa domani?"))
        assertNull(runner.answer("raccontami una barzelletta"))
        assertNull(LocalInfoRunner(run = { _, _ -> DeviceToolResult.fail("x") }, localTime = { null }).answer("che tempo fa?"))
    }

    // ── Frasi ───────────────────────────────────────────────────────────────

    @Test fun answersReadWell() {
        val today = JsonObject(weatherResult + ("day_offset" to JsonPrimitive(0)))
        assertEquals(
            "Adesso a Milano ci sono 14°, coperto. Oggi: coperto, fra 9° e 16°, pioggia poco probabile (10%).",
            LocalAnswers.weather(today),
        )
        val cached = JsonObject(today + mapOf("source" to JsonPrimitive("cache"), "fetched_at" to JsonPrimitive("2026-10-11T08:05:00+02:00")))
        assertEquals(
            "Oggi a Milano: coperto, fra 9° e 16°, pioggia poco probabile (10%). Sono senza rete: sono le previsioni salvate il 11/10 alle 8:05.",
            LocalAnswers.weather(cached),
        )
        assertEquals(
            "Sei connesso in Wi-Fi e internet funziona, ma il server di casa non risponde.",
            LocalAnswers.deviceStatus(json("""{"network":{"type":"wifi","internet":true,"server":false}}"""), "network"),
        )
        assertEquals("Non c'è connessione: né Wi-Fi né dati mobili.", LocalAnswers.deviceStatus(json("""{"network":{"type":"none"}}"""), "network"))
        assertEquals("La prossima sveglia suona domani alle 7:05.", LocalAnswers.nextAlarm(json("""{"set":true,"hour":7,"minute":5,"day_offset":1}""")))
        assertEquals("Non c'è nessuna sveglia attiva.", LocalAnswers.nextAlarm(json("""{"set":false}""")))
        assertEquals("Nel calendario del telefono non hai impegni oggi.", LocalAnswers.calendar(json("""{"events":[]}"""), json("""{"label_offset":0}""")))
        assertEquals("Sono le 9:07.", LocalAnswers.now(json("""{"what":"time","hour":9,"minute":7}"""), "it"))
    }
}
