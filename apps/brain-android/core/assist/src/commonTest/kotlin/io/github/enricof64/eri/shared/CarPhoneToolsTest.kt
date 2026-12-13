// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarCall
import io.github.enricof64.eri.shared.assist.car.CarCallStage
import io.github.enricof64.eri.shared.assist.car.CarOrb
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.assist.car.PhoneCallPause
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A phone tool that records its runs; [missingAt] = where a permission is missing. */
private class FakeCarTool(
    override val name: String,
    override val risk: Risk,
    override val alwaysConfirm: Boolean = false,
    private val missing: DevicePermission? = null,
    private val missingAt: String = "prepare",
) : DeviceTool {
    var runs = 0
    override val description = "desc $name"
    override val parameters = buildJsonObject { put("type", "object") }
    override suspend fun prepare(args: JsonObject): Prepared =
        if (missing != null && missingAt == "prepare") Prepared.Done(DeviceErrors.permissionRequired(missing)) else Prepared.Ready(args)
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        if (missing != null && missingAt == "execute") return DeviceErrors.permissionRequired(missing)
        runs++
        return DeviceToolResult.ok("fatto")
    }
}

/** Counts the «Confermi?» asked and answers [answer]. */
private class CountingPrompt(private val answer: Boolean) : ConfirmationPrompt {
    val asked = mutableListOf<String>()
    override suspend fun confirm(action: DeviceAction): Boolean { asked += action.name; return answer }
}

private fun carTools() = listOf(
    FakeCarTool(PhoneTools.READ_NOTIFICATIONS.name, Risk.MEDIUM),
    FakeCarTool(PhoneTools.SEND_SMS.name, Risk.HIGH, alwaysConfirm = true),
    FakeCarTool(PhoneTools.CALL.name, Risk.HIGH, alwaysConfirm = true),
    FakeCarTool(PhoneTools.CONTACTS_SEARCH.name, Risk.LOW),
    FakeCarTool(PhoneTools.CALENDAR_EVENTS.name, Risk.LOW),
    FakeCarTool(PhoneTools.CALENDAR_CREATE.name, Risk.MEDIUM),
    FakeCarTool(PhoneTools.NAVIGATE.name, Risk.LOW),
    FakeCarTool(PhoneTools.MEDIA_CONTROL.name, Risk.LOW),
    FakeCarTool(PhoneTools.SET_VOLUME.name, Risk.LOW),
    FakeCarTool(CarPhoneTools.SET_TIMER, Risk.LOW),
    FakeCarTool(CarPhoneTools.CURRENT_LOCATION, Risk.LOW),
    // not a car tool: never announced
    FakeCarTool(PhoneTools.FLASHLIGHT.name, Risk.LOW),
)

class CarPhoneToolsTest {
    private fun action(name: String, risk: Risk = Risk.LOW) = DeviceAction(id = "a-$name", name = name, args = JsonObject(emptyMap()), risk = risk)

    @Test fun announcedInTheFixedOrderWithoutTheToolsThatMakeNoSenseInTheCar() {
        val specs = CarPhoneTools.agent(carTools()).specs()
        assertEquals(CarPhoneTools.ORDER, specs.map { it.name })
        assertFalse(specs.any { it.name == PhoneTools.FLASHLIGHT.name || it.name == PhoneTools.DND.name || it.name == "open_app" || it.name == "set_alarm" })
        // the same list twice = the same bytes (prompt cache)
        assertEquals(specs, CarPhoneTools.agent(carTools().reversed()).specs())
        // a tool the app does not have is skipped, the order of the rest stays
        val partial = CarPhoneTools.agent(carTools().filter { it.name != PhoneTools.CALL.name }).specs().map { it.name }
        assertEquals(CarPhoneTools.ORDER - PhoneTools.CALL.name, partial)
    }

    @Test fun readingTheMessagesIsAReadInTheCar() {
        val specs = CarPhoneTools.agent(carTools()).specs().associateBy { it.name }
        assertEquals(Risk.LOW, specs.getValue(PhoneTools.READ_NOTIFICATIONS.name).risk)
        assertEquals(Risk.HIGH, specs.getValue(PhoneTools.SEND_SMS.name).risk)
        assertEquals("desc read_notifications", specs.getValue(PhoneTools.READ_NOTIFICATIONS.name).description)
    }

    @Test fun whoInvolvesAnotherPersonOrWritesIsConfirmedTheRestRunsDirectly() = runTest {
        val agent = CarPhoneTools.agent(carTools())
        val confirmed = listOf(PhoneTools.SEND_SMS.name, PhoneTools.CALL.name, PhoneTools.CALENDAR_CREATE.name)
        val direct = CarPhoneTools.ORDER - confirmed.toSet()
        for (n in confirmed) assertTrue(agent.needsConfirmation(action(n)), n)
        for (n in direct) assertFalse(agent.needsConfirmation(action(n)), n)
        // the server repeats the announced risk; a higher one from the server still asks
        assertTrue(agent.needsConfirmation(action(PhoneTools.READ_NOTIFICATIONS.name, Risk.HIGH)))
        // even with a «never ask» threshold, SMS and calls ask
        agent.confirmThreshold = Risk.HIGH
        assertTrue(agent.needsConfirmation(action(PhoneTools.SEND_SMS.name)))
        assertTrue(agent.needsConfirmation(action(PhoneTools.CALL.name)))
    }

    @Test fun dispatchAsksOnlyWhereItMustAndARefusalRunsNothing() = runTest {
        val tools = carTools()
        val agent = CarPhoneTools.agent(tools)
        val yes = CountingPrompt(true)
        assertTrue(agent.execute(action(PhoneTools.READ_NOTIFICATIONS.name), yes).ok)
        assertTrue(agent.execute(action(PhoneTools.MEDIA_CONTROL.name), yes).ok)
        assertTrue(agent.execute(action(PhoneTools.SEND_SMS.name, Risk.HIGH), yes).ok)
        assertEquals(listOf(PhoneTools.SEND_SMS.name), yes.asked)
        val no = CountingPrompt(false)
        val r = agent.execute(action(PhoneTools.CALL.name, Risk.HIGH), no)
        assertFalse(r.ok)
        assertEquals(0, (tools.first { it.name == PhoneTools.CALL.name } as FakeCarTool).runs)
        // no prompt at all (nobody to ask): nothing risky runs
        assertFalse(agent.execute(action(PhoneTools.SEND_SMS.name, Risk.HIGH), null).ok)
    }

    @Test fun aMissingPermissionSaysWhatToEnableOnThePhoneNotTapConsenti() = runTest {
        for (at in listOf("prepare", "execute")) {
            val agent = CarPhoneTools.agent(listOf(FakeCarTool(PhoneTools.CONTACTS_SEARCH.name, Risk.LOW, missing = DevicePermission.CONTACTS, missingAt = at)))
            val r = agent.execute(action(PhoneTools.CONTACTS_SEARCH.name), CountingPrompt(true))
            assertFalse(r.ok)
            // the stable head stays: clients and the server read it
            assertEquals(DevicePermission.CONTACTS, DeviceErrors.missingPermission(r.error), at)
            val error = assertNotNull(r.error)
            assertTrue("ERI in auto" in error, error)
            assertTrue("a auto ferma" in error, error)
            assertFalse("Consenti" in error, error)
        }
        // a call without the phone permission: no «Confermi?» for something that cannot run
        val prompt = CountingPrompt(true)
        val call = CarPhoneTools.agent(listOf(FakeCarTool(PhoneTools.CALL.name, Risk.HIGH, alwaysConfirm = true, missing = DevicePermission.PHONE)))
        assertFalse(call.execute(action(PhoneTools.CALL.name, Risk.HIGH), prompt).ok)
        assertTrue(prompt.asked.isEmpty())
    }

    @Test fun otherAnswersAreUntouched() {
        val ok = DeviceToolResult.ok("fatto")
        assertEquals(ok, CarPhoneTools.carResult(ok))
        val notFound = DeviceErrors.result(DeviceErrors.NOT_FOUND, "nessun contatto «Zorro»")
        assertEquals(notFound, CarPhoneTools.carResult(notFound))
    }

    @Test fun anotherAppNamesItselfAndItsOwnPageInTheMessages() {
        val m = CarPhoneTools.permissionMessage(DevicePermission.CONTACTS, app = "ERI Auto", page = "ERI Auto")
        assertTrue("ERI Auto non ha il permesso" in m, m)
        assertTrue(CarPhoneTools.SETUP_PAGE !in m, m)
        assertEquals(
            "Da abilitare sul telefono: Contatti (ERI Auto)",
            CarPhoneTools.missingHint(listOf(DevicePermission.CONTACTS), page = "ERI Auto"),
        )
    }

    @Test fun everyPermissionHasACarMessage() {
        for (p in DevicePermission.entries) {
            val m = CarPhoneTools.permissionMessage(p)
            assertTrue(CarPhoneTools.SETUP_PAGE in m, p.name)
        }
        assertNull(CarPhoneTools.missingHint(emptyList()))
        assertEquals(
            "Da abilitare sul telefono: SMS, Accesso alle notifiche (${CarPhoneTools.SETUP_PAGE})",
            CarPhoneTools.missingHint(listOf(DevicePermission.SMS, DevicePermission.NOTIFICATIONS)),
        )
    }

    // ── ERI pauses during a phone call ──────────────────────────────────────

    @Test fun aPhoneCallPausesEriAndItsEndResumesHer() {
        val g = PhoneCallPause()
        assertEquals(PhoneCallPause.Action.NONE, g.onAudioMode(busy = false, callActive = true))
        assertEquals(PhoneCallPause.Action.PAUSE, g.onAudioMode(busy = true, callActive = true))       // ringing
        assertEquals(PhoneCallPause.Action.NONE, g.onAudioMode(busy = true, callActive = true))        // answered: still a call
        assertTrue(g.paused)
        assertEquals(PhoneCallPause.Action.RESUME, g.onAudioMode(busy = false, callActive = true))     // hung up
        assertFalse(g.paused)
        // ERI's call ended during the phone call: nothing to resume
        assertEquals(PhoneCallPause.Action.PAUSE, g.onAudioMode(busy = true, callActive = true))
        assertEquals(PhoneCallPause.Action.NONE, g.onAudioMode(busy = false, callActive = false))
        // a phone call with no ERI call does nothing
        assertEquals(PhoneCallPause.Action.NONE, g.onAudioMode(busy = true, callActive = false))
        g.onAudioMode(busy = true, callActive = true)
        g.reset()
        assertEquals(PhoneCallPause.Action.NONE, g.onAudioMode(busy = false, callActive = true))
    }

    @Test fun theAudioModesOfACall() {
        // AudioManager: NORMAL 0, RINGTONE 1, IN_CALL 2, IN_COMMUNICATION 3, CALL_SCREENING 4
        assertFalse(PhoneCallPause.busy(0))
        assertTrue(PhoneCallPause.busy(1))
        assertTrue(PhoneCallPause.busy(2))
        assertTrue(PhoneCallPause.busy(3))
        assertTrue(PhoneCallPause.busy(4))
        assertFalse(PhoneCallPause.busy(-1))
    }

    @Test fun theCarScreenSaysEriWaitsForThePhoneCall() {
        val v = CarCall.view(CarCallStage.ACTIVE, VoiceState(phase = VoicePhase.IDLE), onPhone = true)
        assertEquals(CarCall.PHONE_CALL_STATUS, v.status)
        assertEquals(CarOrb.IDLE, v.orb)
        // not in a call: the usual line
        assertEquals("In pausa · tocca «Parla con ERI»", CarCall.view(CarCallStage.ACTIVE, VoiceState(phase = VoicePhase.IDLE)).status)
        // no ERI call: the phone call does not change the start screen
        assertEquals("Tocca «Parla con ERI» e parla", CarCall.view(CarCallStage.OFF, VoiceState(), onPhone = true).status)
    }
}
