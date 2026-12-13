// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject

/**
 * SPEC §172: the phone tools of ERI Chat's car call (the ERI orb in Android
 * Auto). Pure rules, tested without Android; app-chat `car/` builds the tools.
 *
 * - **Which, in which order** ([ORDER]): what makes sense at the wheel. The
 *   list is announced in the call's `hello` and must stay byte-identical
 *   between turns (prompt cache): a new tool goes at the end. Not here:
 *   alarms and `open_app` (an activity started from the background is dropped
 *   by Android), «Non disturbare» and the torch (nothing to do while driving).
 * - **Confirmations**: whatever involves another person or writes data asks
 *   first by voice (`send_sms`, `call`: always; `calendar_create`: medium
 *   risk); controls and reads run directly. Reading the notifications is a
 *   read: in the car it is announced as LOW ([CAR_RISK]), so «leggimi i
 *   messaggi» needs no «Confermi?».
 * - **Permissions** ([permissionMessage]): a missing one cannot be granted at
 *   the wheel; ERI says exactly what to enable on the phone, once parked.
 */
object CarPhoneTools {
    const val SET_TIMER = "set_timer"
    const val CURRENT_LOCATION = "current_location"

    /** The order announced to the server. Append only. */
    val ORDER: List<String> = listOf(
        SET_TIMER,
        PhoneTools.CONTACTS_SEARCH.name,
        PhoneTools.SEND_SMS.name,
        PhoneTools.CALL.name,
        PhoneTools.CALENDAR_EVENTS.name,
        PhoneTools.CALENDAR_CREATE.name,
        PhoneTools.NAVIGATE.name,
        PhoneTools.MEDIA_CONTROL.name,
        PhoneTools.SET_VOLUME.name,
        PhoneTools.READ_NOTIFICATIONS.name,
        // SPEC §40: only the server asks for it, never offered to the model
        CURRENT_LOCATION,
    )

    /** Risk overrides in the car: reads that would ask «Confermi?» on the phone. */
    val CAR_RISK: Map<String, Risk> = mapOf(PhoneTools.READ_NOTIFICATIONS.name to Risk.LOW)

    /**
     * What the car call's tools need, in the order the «ERI in auto» page lists
     * them (besides the microphone of §170). Location stays in Account (§40).
     */
    val PERMISSIONS: List<DevicePermission> = listOf(
        DevicePermission.PHONE, DevicePermission.SMS, DevicePermission.CONTACTS,
        DevicePermission.NOTIFICATIONS, DevicePermission.CALENDAR,
    )

    /** The car's short hint when something is off: one line, at the call's start. */
    fun missingHint(missing: List<DevicePermission>, page: String = SETUP_PAGE): String? =
        if (missing.isEmpty()) null else "Da abilitare sul telefono: ${missing.joinToString(", ") { it.label }} ($page)"

    /** The settings page in ERI Chat where everything below is enabled. */
    const val SETUP_PAGE = "ERI Chat → Impostazioni → ERI in auto"

    /** The app named in [permissionMessage] by default; ERI Auto passes its own name and page. */
    const val DEFAULT_APP = "ERI Chat"

    /**
     * What the model reads when [p] is missing. It keeps the stable head
     * (`permission_required[<key>]: …`) and tells ERI to say what to enable,
     * on the phone, once parked — never «tap Consenti» (nothing to tap in the car).
     */
    fun permissionMessage(p: DevicePermission, app: String = DEFAULT_APP, page: String = SETUP_PAGE): String {
        val what = when (p) {
            DevicePermission.CONTACTS -> "la rubrica (Contatti)"
            DevicePermission.SMS -> "gli SMS"
            DevicePermission.PHONE -> "le chiamate (Telefono)"
            DevicePermission.CALENDAR -> "il calendario"
            DevicePermission.LOCATION -> "la posizione"
            DevicePermission.NOTIFICATIONS -> "l'accesso alle notifiche (per leggere i messaggi)"
            DevicePermission.DND -> "l'accesso a Non disturbare"
        }
        return "$app non ha il permesso per $what. Al volante non si può concedere: di' all'utente, " +
            "in una frase, che a auto ferma sul telefono apra $page e lo attivi. Non provare altri modi."
    }

    /** [r] with the car's permission message instead of the phone's «tap Consenti». */
    fun carResult(r: DeviceToolResult, app: String = DEFAULT_APP, page: String = SETUP_PAGE): DeviceToolResult {
        if (r.ok) return r
        val p = DeviceErrors.missingPermission(r.error) ?: return r
        return DeviceErrors.result(DeviceErrors.PERMISSION_REQUIRED, permissionMessage(p, app, page), p.key)
    }

    /**
     * The car call's Device Agent: [tools] in [ORDER] (a tool the app does not
     * have is skipped), each wrapped by [CarTool]. Threshold MEDIUM, like the
     * phone: SMS and calls always confirm, calendar writes confirm, the rest runs.
     */
    fun agent(tools: List<DeviceTool>, app: String = DEFAULT_APP, page: String = SETUP_PAGE): DeviceAgent {
        val byName = tools.associateBy { it.name }
        return DeviceAgent(ORDER.mapNotNull { n -> byName[n]?.let { CarTool(it, CAR_RISK[n], app, page) } }, confirmThreshold = Risk.MEDIUM)
    }
}

/** A phone tool as the car call runs it: [CarPhoneTools.carResult] on every answer, optional risk override. */
class CarTool(
    private val base: DeviceTool,
    private val riskOverride: Risk? = null,
    private val app: String = CarPhoneTools.DEFAULT_APP,
    private val page: String = CarPhoneTools.SETUP_PAGE,
) : DeviceTool by base {
    override val risk: Risk get() = riskOverride ?: base.risk

    override suspend fun prepare(args: JsonObject): Prepared = when (val p = base.prepare(args)) {
        is Prepared.Done -> Prepared.Done(CarPhoneTools.carResult(p.result, app, page))
        is Prepared.Ready -> p
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult = CarPhoneTools.carResult(base.execute(args), app, page)

    override fun spec() = io.github.enricof64.eri.shared.model.DeviceToolSpec(name, description, parameters, risk)
}

/**
 * SPEC §172: ERI's call pauses while the phone is in a real call (one ERI
 * placed, or one that arrives) and listens again when it ends. Fed with the
 * phone's audio mode ([busy] = ringing, in a call, in a VoIP call).
 */
class PhoneCallPause {
    /** ERI is paused for a phone call now. */
    var paused: Boolean = false
        private set

    enum class Action { NONE, PAUSE, RESUME }

    /** [callActive]: ERI's car call is running. */
    fun onAudioMode(busy: Boolean, callActive: Boolean): Action = when {
        busy && callActive && !paused -> { paused = true; Action.PAUSE }
        !busy && paused -> { paused = false; if (callActive) Action.RESUME else Action.NONE }
        else -> Action.NONE
    }

    /** ERI's call ended: nothing to resume. */
    fun reset() { paused = false }

    companion object {
        // android.media.AudioManager modes (the values are part of the platform API)
        private const val MODE_RINGTONE = 1
        private const val MODE_IN_CALL = 2
        private const val MODE_IN_COMMUNICATION = 3
        private const val MODE_CALL_SCREENING = 4
        private const val MODE_CALL_REDIRECT = 5
        private const val MODE_COMMUNICATION_REDIRECT = 6

        /** The audio mode means a phone (or VoIP) call is ringing or under way. */
        fun busy(mode: Int): Boolean = mode in setOf(
            MODE_RINGTONE, MODE_IN_CALL, MODE_IN_COMMUNICATION, MODE_CALL_SCREENING, MODE_CALL_REDIRECT, MODE_COMMUNICATION_REDIRECT,
        )
    }
}
