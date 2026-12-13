// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.LocalAssistant
import io.github.enricof64.eri.shared.assist.local.LocalFirst
import io.github.enricof64.eri.shared.assist.local.LocalModel
import io.github.enricof64.eri.shared.assist.local.LocalModelReply
import io.github.enricof64.eri.shared.assist.local.LocalModelRequest
import io.github.enricof64.eri.shared.assist.local.LocalOutcome
import io.github.enricof64.eri.shared.assist.local.LocalPrompt
import io.github.enricof64.eri.shared.assist.local.OfflineCause
import io.github.enricof64.eri.shared.assist.local.OfflineQueue
import io.github.enricof64.eri.shared.assist.local.RouteInput
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.local.TierRouter
import io.github.enricof64.eri.shared.assist.local.TurnOrigin
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

private class RecTool(override val name: String, override val risk: Risk = Risk.LOW, val fail: String? = null) : DeviceTool {
    var runs = 0
    var lastArgs: JsonObject? = null
    override val description = name
    override val parameters = buildJsonObject { put("type", "object") }
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        runs++; lastArgs = args
        return fail?.let { DeviceToolResult.fail(it) } ?: DeviceToolResult.ok("ok")
    }
}

private class FakeModel(var reply: String, override val ready: Boolean = true, val delayMs: Long = 0) : LocalModel {
    var calls = 0
    var lastRequest: LocalModelRequest? = null
    override suspend fun generate(request: LocalModelRequest): String {
        calls++; lastRequest = request
        if (delayMs > 0) delay(delayMs)
        return reply
    }
}

class MemoryKv : KeyValueStorage {
    val map = mutableMapOf<String, String>()
    override fun getString(key: String) = map[key]
    override fun putString(key: String, value: String?) { if (value == null) map.remove(key) else map[key] = value }
}

class TierRouterTest {

    private fun route(text: String, online: Boolean = true, model: Boolean = true, thinking: Boolean = false, private: Boolean = false, image: Boolean = false) =
        TierRouter.route(RouteInput(text, online, model, thinking, private, image))

    @Test fun rulesWinEvenWithThinkingOrOffline() {
        assertEquals(Tier.RULES, route("timer di 3 minuti").tier)
        assertEquals(Tier.RULES, route("timer di 3 minuti", thinking = true).tier) // un timer non arriva MAI al cloud che ragiona
        assertEquals(Tier.RULES, route("timer di 3 minuti", online = false, model = false).tier)
        assertEquals("regola_L0:timer", route("timer di 3 minuti").reason)
    }

    @Test fun thinkingGoesToTier3() {
        assertEquals(Tier.CLOUD_THINKING, route("pensaci bene: conviene il mutuo a tasso fisso?").tier)
        assertEquals(Tier.CLOUD_THINKING, route("Ragiona passo passo su questo problema").tier)
        assertEquals(Tier.CLOUD_THINKING, route("think carefully about my options", model = false).tier)
        assertEquals(Tier.CLOUD_THINKING, route("riassumi la giornata", thinking = true).tier)
    }

    @Test fun personalDataGoesToCloud() {
        listOf(
            "cosa ho fatto ieri?", "quando è il compleanno di Marco?", "che tempo fa domani a Torino?",
            "accendi le luci del salotto", "cerca su internet la ricetta della carbonara", "ricordami di comprare il latte",
            "chi è Bob?", "leggi i miei task", "trova la fattura della luce", "manda a Bob che arrivo",
            "cosa vedi qui?",
        ).forEach { assertEquals(Tier.CLOUD, route(it).tier, it) }
        assertEquals(Tier.CLOUD, route("quanto fa 2 per 3", image = true).tier)
    }

    @Test fun serverReachableMeansServerEvenWithTheModelLoaded() {
        // 07/10 sul telefono di prova: «Ciao» servito da Gemma (7,6 s di caricamento + 4,4 di generazione)
        // quando il server rispondeva in 2,8 s. Server raggiungibile → server, sempre.
        listOf(
            "Ciao", "ciao come stai", "quanto fa 17 per 23?", "come si dice grazie in giapponese?",
            "mettimi la suoneria in silenzioso", "raccontami una barzelletta",
            "raccontami una storia lunga sui pirati e sulle isole dei Caraibi nel Seicento",
        ).forEach {
            val d = route(it, model = true)
            assertEquals(Tier.CLOUD, d.tier, it)
            assertTrue(d.online, it)
        }
        assertEquals("default_server", route("Ciao").reason)
        assertEquals("comando_telefono_al_server", route("mettimi la suoneria in silenzioso").reason)
        assertEquals("dati_server", route("cosa ho fatto ieri?").reason)
        assertEquals("immagine", route("quanto fa 2 per 3", image = true).reason)
        // le regole deterministiche restano sul telefono anche col server raggiungibile
        assertEquals(Tier.RULES, route("accendi la torcia").tier)
    }

    @Test fun camerasAndHouseAlarmGoToTheServer() {
        // SPEC §187: camera privacy and the house alarm are Home Assistant's, never a phone rule
        listOf(
            "attivami tutte le telecamere", "metti le telecamere in modalità privacy", "disattiva le telecamere",
            "l'allarme è inserito?",
        ).forEach {
            val d = route(it)
            assertEquals(Tier.CLOUD, d.tier, it)
            assertEquals("dati_server", d.reason, it)
            assertTrue(route(it, online = false).deferred, it)   // offline: queued, the phone model never guesses
        }
        assertEquals(Tier.RULES, route("metti la sveglia alle 7").tier)
    }

    @Test fun serverNotRespondingIsLikeOfflineWithItsOwnReason() {
        val d = TierRouter.route(
            RouteInput("Ciao", online = false, localModelReady = true, offlineCause = OfflineCause.SERVER_NOT_RESPONDING),
        )
        assertEquals(Tier.LOCAL_MODEL, d.tier)
        assertEquals("server_non_risponde", d.reason)
        assertEquals("livello=L1 (telefono (modello)) server_raggiungibile=no motivo=server_non_risponde", d.logLine())
        assertEquals("livello=L2 (server) server_raggiungibile=sì motivo=default_server", route("Ciao").logLine())
    }

    @Test fun privateModeKeepsEverythingLocal() {
        assertEquals(Tier.LOCAL_MODEL, route("raccontami una barzelletta", private = true).tier)
        assertEquals("privata", route("raccontami una barzelletta", private = true).reason)
    }

    @Test fun offlineOnlyTiers0And1() {
        val a = route("quanto fa 17 per 23?", online = false)
        assertEquals(Tier.LOCAL_MODEL, a.tier); assertFalse(a.deferred); assertFalse(a.online)
        val b = route("cosa ho fatto ieri?", online = false)
        assertEquals(Tier.LOCAL_MODEL, b.tier); assertTrue(b.deferred)
        val c = route("raccontami una barzelletta", online = false, model = false)
        assertTrue(c.deferred); assertEquals("offline:senza_modello", c.reason)
        assertEquals("offline", a.reason)
        // offline, un SMS a un nome della rubrica resta fattibile sul telefono
        val d = route("manda a Bob che arrivo", online = false)
        assertEquals("offline:comando_telefono", d.reason); assertFalse(d.deferred)
        // e il ragionamento non c'è offline
        assertEquals(Tier.LOCAL_MODEL, route("pensaci bene su questo", online = false).tier)
    }

    @Test fun tierOfServerTurns() {
        assertEquals(Tier.CLOUD, Tier.ofServer(Timings(model = "eri-tastiera")))
        assertEquals(Tier.CLOUD_THINKING, Tier.ofServer(Timings(model = "eri-high")))
        assertEquals(Tier.RULES, Tier.ofServer(Timings(tier = 0)))
        assertEquals(Tier.CLOUD, Tier.ofServer(null))
        assertEquals(0, BrainJson.decodeFromString(Timings.serializer(), """{"total":3,"tier":0}""").tier)
    }

    @Test fun properNames() {
        assertTrue(TierRouter.hasProperName("manda a Bob che arrivo"))
        assertFalse(TierRouter.hasProperName("Metti la sveglia"))
        assertFalse(TierRouter.hasProperName("chiedi a ERI un SMS"))
        assertFalse(TierRouter.hasProperName("Ciao. Come stai?"))
    }

    // ── LocalAssistant / LocalFirst con modello e Device Agent finti ────────

    private val timerTool = RecTool("set_timer")
    private val smsTool = RecTool("send_sms", Risk.HIGH)
    private val agent = DeviceAgent(listOf(timerTool, RecTool("open_app", fail = "nessuna app trovata per «pippo»"), smsTool, RecTool("flashlight")))

    @Test fun tier0ExecutesWithoutModel() = runTest {
        val model = FakeModel("{}")
        val lf = LocalFirst(LocalAssistant(agent, model), online = { true })
        val r = lf.handle("timer di 3 minuti", TurnOrigin.TYPED, null)!!
        assertEquals(Tier.RULES, r.tier)
        assertEquals("Timer di 3 minuti avviato", r.text)
        assertEquals(180, timerTool.lastArgs?.int("seconds"))
        assertEquals(0, model.calls)
        assertEquals(0, r.timings().tier)
    }

    @Test fun everyDecisionIsLogged() = runTest {
        val lines = mutableListOf<String>()
        val model = FakeModel("""{"kind":"answer","say":"ok","confidence":0.9}""")
        val lf = LocalFirst(LocalAssistant(agent, model), online = { true }, routeLog = { lines += it })
        assertNull(lf.handle("Ciao", TurnOrigin.TYPED, null))
        assertEquals(0, model.calls) // online: il modello locale non si tocca
        lf.handle("timer di 3 minuti", TurnOrigin.VOICE_SERVER_STT, null)
        assertEquals(2, lines.size)
        assertTrue(lines[0].startsWith("livello=L2 (server) server_raggiungibile=sì motivo=default_server"), lines[0])
        assertTrue(lines[1].startsWith("livello=L0 (telefono (regole)) server_raggiungibile=sì motivo=regola_L0:timer"), lines[1])
        val off = mutableListOf<String>()
        LocalFirst(LocalAssistant(agent, model), online = { false }, offlineCause = { OfflineCause.SERVER_NOT_RESPONDING }, routeLog = { off += it })
            .handle("Ciao", TurnOrigin.TYPED, null)
        assertTrue(off.single().contains("server_raggiungibile=no motivo=server_non_risponde"), off.single())
    }

    @Test fun tier0FailureEscalatesOnlyWhenOnline() = runTest {
        assertNull(LocalFirst(LocalAssistant(agent, null), online = { true }).handle("apri pippo", TurnOrigin.TYPED, null))
        val off = LocalFirst(LocalAssistant(agent, null), online = { false }).handle("apri pippo", TurnOrigin.TYPED, null)!!
        assertTrue(off.text.startsWith("Non ci sono riuscito"), off.text)
    }

    @Test fun voiceWithServerSttOnlyInterceptsTier0() = runTest {
        val model = FakeModel("""{"kind":"answer","say":"391","confidence":0.9}""")
        val lf = LocalFirst(LocalAssistant(agent, model), online = { true })
        assertNull(lf.handle("quanto fa 17 per 23?", TurnOrigin.VOICE_SERVER_STT, null))
        assertEquals(0, model.calls)
        assertEquals(Tier.RULES, lf.handle("accendi la torcia", TurnOrigin.VOICE_SERVER_STT, null)!!.tier)
    }

    @Test fun tier1AnswerAndConfidence() = runTest {
        val model = FakeModel("""```json {"kind":"answer","say":"Fa 391.","confidence":0.92} ```""")
        // online il livello 1 c'è solo in modalità privata (il server non si interpella per scelta)
        val lf = LocalFirst(LocalAssistant(agent, model, localTime = { "2026-10-06T21:00:00+02:00" }), online = { true }, privateMode = { true })
        val r = lf.handle("quanto fa 17 per 23?", TurnOrigin.TYPED, null)!!
        assertEquals(Tier.LOCAL_MODEL, r.tier)
        assertEquals("Fa 391.", r.text)
        assertTrue(model.lastRequest!!.user.contains("local time 2026-10-06T21:00"))
        assertTrue(model.lastRequest!!.jsonSchema.contains("\"set_timer\""))
        // bassa confidenza, online → cloud
        model.reply = """{"kind":"answer","say":"forse 400","confidence":0.3}"""
        assertNull(lf.handle("quanto fa 17 per 23?", TurnOrigin.TYPED, null))
        // bassa confidenza, offline → risponde comunque, dicendo che è offline
        val off = LocalFirst(LocalAssistant(agent, model), online = { false }).handle("quanto fa 17 per 23?", TurnOrigin.TYPED, null)!!
        assertEquals("Sono offline, rispondo in locale: forse 400", off.text)
        assertTrue(off.offline)
    }

    @Test fun tier1ToolCallGoesThroughDeviceAgentWithConfirmation() = runTest {
        val model = FakeModel("""{"kind":"tool","tool":"send_sms","args":{"to":"Bob","text":"arrivo"},"say":"Mando l'SMS","confidence":0.9}""")
        val asked = mutableListOf<DeviceAction>()
        val prompt = ConfirmationPrompt { asked += it; false }
        val lf = LocalFirst(LocalAssistant(agent, model), online = { false })
        val r = lf.handle("manda a Bob che arrivo", TurnOrigin.TYPED, prompt)!!
        assertEquals(1, asked.size) // SMS: conferma sempre, anche dal modello locale
        assertEquals(0, smsTool.runs)
        assertTrue(r.text.startsWith("Non ci sono riuscito"), r.text)
        assertEquals(false, r.actions.single().ok)
    }

    @Test fun tier1UnknownToolOrEscalateGoesUp() = runTest {
        val model = FakeModel("""{"kind":"tool","tool":"format_disk","args":{},"confidence":1}""")
        val lf = LocalFirst(LocalAssistant(agent, model), online = { true }, privateMode = { true })
        assertNull(lf.handle("cosa significa serendipità?", TurnOrigin.TYPED, null))
        model.reply = """{"kind":"escalate","confidence":1}"""
        assertNull(lf.handle("cosa significa serendipità?", TurnOrigin.TYPED, null))
        model.reply = "non è JSON"
        assertNull(lf.handle("cosa significa serendipità?", TurnOrigin.TYPED, null))
        assertEquals(3, model.calls) // il modello è stato interpellato tre volte, e ha rimandato su tre volte
        // offline, lo stesso rimando diventa una richiesta in coda
        val off = LocalFirst(LocalAssistant(agent, model), online = { false }).handle("cosa significa serendipità?", TurnOrigin.TYPED, null)!!
        assertTrue(off.deferred)
    }

    @Test fun offlineNeedingServerIsQueuedAndDrained() = runTest {
        val kv = MemoryKv()
        val queue = OfflineQueue(kv)
        val lf = LocalFirst(LocalAssistant(agent, FakeModel("{}")), online = { false }, queue = queue, profileId = { "p1" }, now = { "2026-10-06T21:00" })
        val r = lf.handle("cosa ho fatto ieri?", TurnOrigin.TYPED, null)!!
        assertTrue(r.deferred)
        assertTrue(r.text.startsWith("Sono offline"))
        lf.handle("cosa ho fatto ieri?", TurnOrigin.TYPED, null) // doppione: una sola voce
        assertEquals(1, queue.all().size)
        assertEquals("p1", queue.all().single().profileId)

        // la rete torna: prima volta il server cade ancora, poi risponde
        var fail = true
        val notified = mutableListOf<String>()
        assertEquals(0, queue.drain({ if (fail) error("offline") else "Ieri eri a Torino" }, notify = { _, a -> notified += a }))
        assertEquals(1, queue.all().single().attempts)
        fail = false
        assertEquals(1, queue.drain({ "Ieri eri a Torino" }, notify = { _, a -> notified += a }))
        assertEquals(listOf("Ieri eri a Torino"), notified)
        assertTrue(queue.all().isEmpty())
    }

    @Test fun modelTimeoutOfflineIsDeferredNotHung() = runTest {
        val model = FakeModel("""{"kind":"answer","say":"tardi","confidence":1}""", delayMs = 60_000)
        val lf = LocalFirst(LocalAssistant(agent, model, modelTimeoutMs = 1_000), online = { false })
        val r = lf.handle("quanto fa 17 per 23?", TurnOrigin.TYPED, null)!!
        assertTrue(r.deferred)
        assertEquals("local_timeout", r.reason)
    }

    @Test fun replyParserIsTolerant() {
        val names = setOf("set_timer")
        assertIs<LocalModelReply.ToolCall>(LocalModelReply.parse("""{"kind":"tool","tool":"set_timer","args":{"seconds":60},"confidence":0.8}""", names))
        assertIs<LocalModelReply.Invalid>(LocalModelReply.parse("""{"kind":"tool","tool":"call","args":{}}""", names))
        assertIs<LocalModelReply.Invalid>(LocalModelReply.parse("""{"kind":"answer"}""", names))
        assertIs<LocalModelReply.Escalate>(LocalModelReply.parse("""Ecco: {"kind":"escalate"}""", names))
        assertEquals(0.5, LocalModelReply.parse("""{"kind":"answer","say":"ciao"}""", names).confidence)
        assertEquals(0.3, LocalModelReply.parse("""{"kind":"answer","say":"ciao","confidence":"low"}""", names).confidence)
        assertEquals(0.9, LocalModelReply.parse("""{"kind":"answer","say":"ciao","confidence":"high"}""", names).confidence)
        // lo schema è JSON valido con l'elenco degli strumenti
        val schema = BrainJson.parseToJsonElement(LocalPrompt.schema(listOf("set_timer", "flashlight"))).jsonObject
        assertTrue(schema.toString().contains("flashlight"))
        assertTrue(LocalAssistantSmoke.ok())
    }
}

/** Il prompt di sistema resta corto: ogni token costa prefill sul telefono. */
private object LocalAssistantSmoke {
    fun ok(): Boolean {
        val specs = io.github.enricof64.eri.shared.device.PhoneTools.ORDER.map { it.spec() }
        val sys = LocalPrompt.system(specs, online = true)
        return sys.length < 3_000 && sys.contains("send_sms") && sys.contains("media_control")
    }
}
