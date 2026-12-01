// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.device.ConfirmEdits
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.ContactCandidate
import io.github.enricof64.eri.shared.device.ContactMatcher
import io.github.enricof64.eri.shared.device.ContactResolution
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.IsoDateTime
import io.github.enricof64.eri.shared.device.LabeledNumber
import io.github.enricof64.eri.shared.device.NameText
import io.github.enricof64.eri.shared.device.Navigation
import io.github.enricof64.eri.shared.device.PhoneNumbers
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.device.Redaction
import io.github.enricof64.eri.shared.device.RiskPolicy
import io.github.enricof64.eri.shared.device.SensitiveApps
import io.github.enricof64.eri.shared.device.dedupeNumbers
import io.github.enricof64.eri.shared.device.pickNumber
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SMS finto: la preparazione risolve il nome come farebbe la rubrica. */
private class PreparingSms(private val permission: Boolean = true) : DefinedTool(PhoneTools.SEND_SMS) {
    var sentText: String? = null
    var sentTo: String? = null
    override suspend fun prepare(args: JsonObject): Prepared {
        if (!permission) return Prepared.Done(DeviceErrors.permissionRequired(DevicePermission.SMS))
        val to = args.string("to") ?: return Prepared.Done(DeviceErrors.invalid("to mancante"))
        if (to == "Beatrice") return Prepared.Done(DeviceErrors.result(DeviceErrors.AMBIGUOUS, "due Beatrice"))
        return Prepared.Ready(JsonObject(args + ("number" to JsonPrimitive("+33639980002"))), "SMS a $to · +33 6 39 98 00 02")
    }
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        sentText = args.string("text"); sentTo = args.string("number")
        return DeviceToolResult.ok("inviato")
    }
}

private class LowTool(val always: Boolean) : DefinedTool(PhoneTools.FLASHLIGHT) {
    var ran = false
    override val alwaysConfirm: Boolean get() = always
    override suspend fun execute(args: JsonObject): DeviceToolResult { ran = true; return DeviceToolResult.ok("ok") }
}

private fun sms(to: String, text: String = "arrivo") = DeviceAction(
    "a1", "t1", "send_sms", buildJsonObject { put("to", to); put("text", text) }, Risk.HIGH, "Mando a $to?",
)

class PhoneToolsTest {

    // ── Specifiche: stabili, ordinate, leggere ──────────────────────────────

    @Test fun specsAreDeterministicAndOrdered() {
        val a = BrainJson.encodeToString(ListSerializer(DeviceToolSpec.serializer()), PhoneTools.ORDER.map { it.spec() })
        val b = BrainJson.encodeToString(ListSerializer(DeviceToolSpec.serializer()), PhoneTools.ORDER.map { it.spec() })
        assertEquals(a, b)
        val names = PhoneTools.ORDER.map { it.name }
        assertEquals(names.distinct(), names)
        assertEquals(
            listOf(
                "contacts_search", "send_sms", "call", "calendar_events", "calendar_create", "navigate",
                "media_control", "set_volume", "dnd", "flashlight", "read_notifications",
            ),
            names,
        )
        // Il blocco va al server a OGNI turno: resta piccolo (≈ 3.500 caratteri, ≈ 900 token;
        // +≈130 dal §189.31: `call.via`, il canale WhatsApp nominato).
        assertTrue(a.length < 3550, "blocco strumenti P2 troppo grande: ${a.length} caratteri")
        // Niente date/ore nelle descrizioni (cache del prompt).
        assertFalse(Regex("\\d{4}-\\d{2}-\\d{2}").containsMatchIn(a))
    }

    /** SPEC §189.31: `call.via` is optional and lists exactly the server's channel values. */
    @Test fun callNamesItsChannelOnlyWhenAsked() {
        val p = PhoneTools.CALL.parameters
        val required = (p["required"] as kotlinx.serialization.json.JsonArray).map { (it as kotlinx.serialization.json.JsonPrimitive).content }
        assertEquals(listOf("to"), required)
        val via = (p["properties"] as JsonObject)["via"] as JsonObject
        val values = (via["enum"] as kotlinx.serialization.json.JsonArray).map { (it as kotlinx.serialization.json.JsonPrimitive).content }
        assertEquals(listOf("cell", "whatsapp", "whatsapp_business", "whatsapp_clone"), values)
    }

    @Test fun risksMatchTheSpec() {
        val risk = PhoneTools.ORDER.associate { it.name to it.risk }
        assertEquals(Risk.HIGH, risk["send_sms"]); assertEquals(Risk.HIGH, risk["call"])
        assertEquals(Risk.MEDIUM, risk["calendar_create"]); assertEquals(Risk.MEDIUM, risk["read_notifications"])
        listOf("contacts_search", "calendar_events", "navigate", "media_control", "set_volume", "dnd", "flashlight")
            .forEach { assertEquals(Risk.LOW, risk[it], it) }
        assertTrue(PhoneTools.SEND_SMS.alwaysConfirm); assertTrue(PhoneTools.CALL.alwaysConfirm)
    }

    // ── Rischio e conferme ──────────────────────────────────────────────────

    @Test fun riskPolicy() {
        assertTrue(RiskPolicy.needsConfirmation(Risk.HIGH, Risk.LOW, Risk.MEDIUM))
        assertTrue(RiskPolicy.needsConfirmation(Risk.LOW, Risk.HIGH, Risk.MEDIUM)) // il server alza
        assertFalse(RiskPolicy.needsConfirmation(Risk.LOW, Risk.LOW, Risk.MEDIUM))
        assertFalse(RiskPolicy.needsConfirmation(Risk.MEDIUM, Risk.LOW, Risk.HIGH))
        assertTrue(RiskPolicy.needsConfirmation(null, Risk.LOW, Risk.HIGH)) // sconosciuto = alto
        assertTrue(RiskPolicy.needsConfirmation(Risk.LOW, Risk.LOW, Risk.HIGH, always = true))
    }

    @Test fun alwaysConfirmIgnoresThreshold() = runTest {
        val t = LowTool(always = true)
        val agent = DeviceAgent(listOf(t), confirmThreshold = Risk.HIGH)
        val a = DeviceAction("x", null, "flashlight", buildJsonObject { put("on", true) })
        assertTrue(agent.needsConfirmation(a))
        assertFalse(agent.execute(a, ConfirmationPrompt { false }).ok); assertFalse(t.ran)
        val free = LowTool(always = false)
        assertTrue(DeviceAgent(listOf(free)).execute(a, null).ok); assertTrue(free.ran)
    }

    @Test fun prepareRunsBeforeConfirmationAndShowsResolvedNumber() = runTest {
        val tool = PreparingSms()
        var shown: DeviceAction? = null
        val r = DeviceAgent(listOf(tool)).execute(sms("Beatrice Rossi"), ConfirmationPrompt { shown = it; true })
        assertTrue(r.ok)
        assertEquals("SMS a Beatrice Rossi · +33 6 39 98 00 02", shown?.confirmText)
        assertEquals("+33639980002", tool.sentTo)
    }

    @Test fun preparedFailureSkipsTheConfirmationCard() = runTest {
        var asked = false
        val prompt = ConfirmationPrompt { asked = true; true }
        val amb = DeviceAgent(listOf(PreparingSms())).execute(sms("Beatrice"), prompt)
        assertFalse(amb.ok); assertFalse(asked)
        assertEquals(DeviceErrors.AMBIGUOUS, DeviceErrors.code(amb.error))
        val perm = DeviceAgent(listOf(PreparingSms(permission = false))).execute(sms("Beatrice Rossi"), prompt)
        assertFalse(perm.ok); assertFalse(asked)
        assertEquals(DevicePermission.SMS, DeviceErrors.missingPermission(perm.error))
    }

    @Test fun editedTextIsWhatGetsSent() = runTest {
        val tool = PreparingSms()
        val prompt = object : ConfirmationPrompt {
            override suspend fun confirm(action: DeviceAction) = true
            override suspend fun review(action: DeviceAction): JsonObject? = ConfirmEdits.withEdit(action, "arrivo tra 10 minuti")
        }
        assertTrue(DeviceAgent(listOf(tool)).execute(sms("Beatrice Rossi"), prompt).ok)
        assertEquals("arrivo tra 10 minuti", tool.sentText)
    }

    @Test fun confirmEdits() {
        val a = sms("Beatrice Rossi", "ciao")
        assertEquals("text", ConfirmEdits.editableArg("send_sms"))
        assertNull(ConfirmEdits.editableArg("call"))
        assertEquals("ciao", ConfirmEdits.editableValue(a))
        assertEquals(a.args, ConfirmEdits.withEdit(a, "  "))
        assertEquals("nuovo", ConfirmEdits.withEdit(a, "nuovo").string("text"))
    }

    @Test fun structuredErrors() {
        val e = DeviceErrors.permissionRequired(DevicePermission.NOTIFICATIONS)
        assertFalse(e.ok)
        assertTrue(e.error!!.startsWith("permission_required[notification_listener]: "))
        assertEquals(DevicePermission.NOTIFICATIONS, DeviceErrors.missingPermission(e.error))
        assertEquals("permission_required", DeviceErrors.code(e.error))
        assertNull(DeviceErrors.missingPermission("rifiutato dall'utente"))
        assertNull(DeviceErrors.code("rifiutato dall'utente"))
        assertEquals("not_found", DeviceErrors.code(DeviceErrors.result(DeviceErrors.NOT_FOUND, "x").error))
    }

    // ── Rubrica ─────────────────────────────────────────────────────────────

    private val book = listOf(
        ContactCandidate("1", "Beatrice Rossi"),
        ContactCandidate("2", "Giuseppe Verdi"),
        ContactCandidate("3", "Ánna Lefèvre"),
        ContactCandidate("4", "Marco Bianchi", nicknames = listOf("Il Biondo")),
        ContactCandidate("5", "Mamma"),
        ContactCandidate("6", "François Dupont"),
    )

    @Test fun normalization() {
        assertEquals("francois dupont", NameText.normalize("  François   DUPONT "))
        assertEquals("d amico", NameText.normalize("D'Amico"))
        assertEquals("strasse", NameText.normalize("Straße"))
        assertEquals(1, NameText.editDistance("beatrice", "beatrixe"))
        assertEquals(3, NameText.editDistance("anna", "giuseppe", max = 2))
    }

    @Test fun contactMatching() {
        fun found(q: String) = (ContactMatcher.resolve(q, book) as? ContactResolution.Found)?.contact?.id
        assertEquals("1", found("Beatrice"))
        assertEquals("1", found("beatrice rossi"))
        assertEquals("1", found("a Beatrice"))
        assertEquals("2", found("Beppe"))
        assertEquals("3", found("anna lefevre"))
        assertEquals("3", found("Anna"))
        assertEquals("4", found("il biondo"))
        assertEquals("5", found("mamma"))
        assertEquals("5", found("maman"))
        assertEquals("6", found("francois"))
        assertEquals("6", found("Fran"))     // prefisso
        assertEquals("1", found("Beatrice Rosi")) // un errore di trascrizione
        assertIs<ContactResolution.NotFound>(ContactMatcher.resolve("Zebedeo", book))
    }

    @Test fun ambiguityReturnsCandidates() {
        val two = book + ContactCandidate("7", "Beatrice Bianchi")
        val r = ContactMatcher.resolve("Beatrice", two)
        assertIs<ContactResolution.Ambiguous>(r)
        assertEquals(setOf("1", "7"), r.candidates.map { it.id }.toSet())
        // Il nome completo scioglie l'ambiguità.
        assertEquals("7", (ContactMatcher.resolve("Beatrice Bianchi", two) as ContactResolution.Found).contact.id)
        // Il preferito (stella) vince il pareggio.
        val starred = book + ContactCandidate("7", "Beatrice Bianchi", starred = true)
        assertEquals("7", (ContactMatcher.resolve("Beatrice", starred) as ContactResolution.Found).contact.id)
        // Lo stesso nome in due account non è un'ambiguità.
        val dup = book + ContactCandidate("8", "Beatrice Rossi")
        assertIs<ContactResolution.Found>(ContactMatcher.resolve("Beatrice", dup))
        // Corrispondenza esatta batte quella parziale.
        val exact = listOf(ContactCandidate("a", "Beatrice"), ContactCandidate("b", "Beatrice Rossi"))
        assertEquals("a", (ContactMatcher.resolve("Beatrice", exact) as ContactResolution.Found).contact.id)
    }

    @Test fun phoneNumbers() {
        assertTrue(PhoneNumbers.looksLikeNumber("+33 6 39 98 00 02"))
        assertTrue(PhoneNumbers.looksLikeNumber("06.12.34.56.78"))
        assertTrue(PhoneNumbers.looksLikeNumber("347-1234567"))
        assertFalse(PhoneNumbers.looksLikeNumber("Beatrice 2"))
        assertFalse(PhoneNumbers.looksLikeNumber("12"))
        assertEquals("+33639980002", PhoneNumbers.clean("+33 6 39 98 00 02"))
        assertEquals("+33639980002", PhoneNumbers.clean("0033 6 39 98 00 02"))
        assertEquals("0639980002", PhoneNumbers.clean("06 39 98 00 02"))
        assertTrue(PhoneNumbers.same("+33 6 39 98 00 02", "06 39 98 00 02"))
        assertFalse(PhoneNumbers.same("+33 6 39 98 00 02", "06 12 34 56 79"))
        val nums = dedupeNumbers(
            listOf(
                LabeledNumber("06 39 98 00 02", "Casa"),
                LabeledNumber("+33639980002", "Cellulare", mobile = true),
                LabeledNumber("07 00 00 00 00", "Lavoro", mobile = true),
            ),
        )
        assertEquals(2, nums.size)
        // Il doppione «Cellulare» prende il posto di quello «Casa»: è lo stesso numero, ma è un cellulare.
        assertEquals(LabeledNumber("+33639980002", "Cellulare", mobile = true), pickNumber(nums))
    }

    @Test fun pickNumberPrefersPrimaryThenMobile() {
        val home = LabeledNumber("01", "Casa"); val mob = LabeledNumber("02", "Cellulare", mobile = true)
        val prim = LabeledNumber("03", "Lavoro", primary = true)
        assertEquals(mob, pickNumber(listOf(home, mob)))
        assertEquals(prim, pickNumber(listOf(home, mob, prim)))
        assertEquals(home, pickNumber(listOf(home)))
        assertNull(pickNumber(emptyList()))
    }

    // ── Date ISO ────────────────────────────────────────────────────────────

    @Test fun isoParsing() {
        val d = assertNotNull(IsoDateTime.parse("2026-10-07"))
        assertTrue(d.dateOnly); assertEquals(0, d.hour); assertEquals("Europe/Paris", d.zoneOr())
        val t = assertNotNull(IsoDateTime.parse("2026-10-07T15:30"))
        assertEquals(15, t.hour); assertEquals(30, t.minute); assertNull(t.offsetMinutes); assertFalse(t.dateOnly)
        assertEquals(120, IsoDateTime.parse("2026-10-07T15:00:00.000+02:00")?.offsetMinutes)
        assertEquals(0, IsoDateTime.parse("2026-10-07T15:00Z")?.offsetMinutes)
        assertEquals(-330, IsoDateTime.parse("2026-10-07T15:00-0530")?.offsetMinutes)
        assertEquals(45, IsoDateTime.parse("2026-10-07 15:00:45")?.second)
        assertEquals("Europe/Rome", IsoDateTime.parse("2026-10-07T15:00[Europe/Rome]")?.zoneOr())
        assertNotNull(IsoDateTime.parse("2028-02-29"))
        listOf("2026-02-29", "2026-13-01", "2026-10-07T25:00", "domani", "", null, "2026-10-07T15")
            .forEach { assertNull(IsoDateTime.parse(it), "doveva fallire: $it") }
    }

    // ── Privacy ─────────────────────────────────────────────────────────────

    @Test fun otpRedaction() {
        val r = Redaction::redactCodes
        assertEquals("Il tuo codice è ••••", r("Il tuo codice è 482913"))
        assertEquals("G-•••• è il codice", r("G-123456 è il codice"))
        assertEquals("Codice •••• valido", r("Codice 123 456 valido"))
        assertEquals("codice:••••", r("codice:5521"))
        assertEquals("PIN ••••.", r("PIN 1234."))
        // Orari, importi, date, telefoni restano.
        assertEquals("Riunione alle 14:30", r("Riunione alle 14:30"))
        assertEquals("Totale 1250,00 €", r("Totale 1250,00 €"))
        assertEquals("Data 06-12-2026", r("Data 06-12-2026"))
        assertEquals("Chiama +33639980002", r("Chiama +33639980002"))
        assertEquals("06 39 98 00 02", r("06 39 98 00 02"))
        assertEquals("123456789", r("123456789"))
    }

    @Test fun sensitiveApps() {
        assertTrue(SensitiveApps.isSensitive("com.google.android.apps.authenticator2"))
        assertTrue(SensitiveApps.isSensitive("com.x8bit.bitwarden"))
        assertTrue(SensitiveApps.isSensitive("fr.creditagricole.androidapp"))
        assertTrue(SensitiveApps.isSensitive("com.boursorama.android.clients"))
        assertTrue(SensitiveApps.isSensitive("com.example.something", "Ma Banque"))
        assertFalse(SensitiveApps.isSensitive("com.whatsapp", "WhatsApp"))
        assertFalse(SensitiveApps.isSensitive("org.thoughtcrime.securesms", "Signal"))
    }

    // ── Navigazione ─────────────────────────────────────────────────────────

    @Test fun navigationLinks() {
        assertEquals("https://waze.com/ul?q=Via%20Roma%201%2C%20Torino&navigate=yes", Navigation.wazeUrl("Via Roma 1, Torino"))
        assertEquals("geo:0,0?q=Caf%C3%A9%20de%20Flore", Navigation.geoUri("Café de Flore"))
        assertEquals("a-b_c.d~", Navigation.percentEncode("a-b_c.d~"))
    }

    @Test fun namedPlaces() {
        val saved = mapOf("casa" to "10 rue de Rivoli, Paris", "lavoro" to "", "palestra" to "Via Po 3")
        assertEquals(Navigation.Target.Address("10 rue de Rivoli, Paris", "casa"), Navigation.resolve("a casa", saved))
        assertEquals(Navigation.Target.Address("10 rue de Rivoli, Paris", "casa"), Navigation.resolve("Maison", saved))
        assertEquals(Navigation.Target.MissingPlace("lavoro"), Navigation.resolve("ufficio", saved))
        assertEquals(Navigation.Target.Address("Via Po 3", "palestra"), Navigation.resolve("Palestra", saved))
        assertEquals(Navigation.Target.Address("Gare de Lyon"), Navigation.resolve(" Gare de Lyon ", saved))
        assertEquals(Navigation.Target.MissingPlace("casa"), Navigation.resolve("casa", emptyMap()))
    }
}
