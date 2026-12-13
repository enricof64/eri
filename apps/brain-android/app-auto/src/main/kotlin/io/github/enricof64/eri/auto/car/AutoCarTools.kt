// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.auto.car

import android.util.Log
import androidx.car.app.CarContext
import io.github.enricof64.eri.assist.car.CAR_TAG
import io.github.enricof64.eri.assist.car.CarCallTool
import io.github.enricof64.eri.assist.car.CarNavigateTool
import io.github.enricof64.eri.assist.car.CarVoiceConfirmer
import io.github.enricof64.eri.assist.device.CallTool
import io.github.enricof64.eri.assist.device.ContactsSearchTool
import io.github.enricof64.eri.assist.device.MediaControlTool
import io.github.enricof64.eri.assist.device.NavigateTool
import io.github.enricof64.eri.assist.device.PlacesStore
import io.github.enricof64.eri.assist.device.SetVolumeTool
import io.github.enricof64.eri.auto.AutoContainer
import io.github.enricof64.eri.auto.AutoSetup
import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.assist.voice.VoiceConfirmPort
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.util.Locale
import kotlin.math.ceil

/**
 * The phone tools of the car call in ERI Auto: the subset of ERI Chat's car tools that needs no
 * permission Google Play restricts. In [CarPhoneTools.ORDER], a tool not listed here is skipped:
 * timer, contacts, call (always after «Confermi?»), navigation, music, volume.
 * NOT here, on purpose: SMS, reading the notifications, the calendar and the location. The
 * `hello` announces the shorter list, so the server never offers the model what the app cannot do.
 * [timerScope] lives as long as the car session; [onTimerEnd] says the end aloud in the car.
 */
fun autoCarAgent(
    carContext: CarContext,
    timerScope: CoroutineScope,
    onTimerEnd: (String?) -> Unit,
): DeviceAgent {
    val ctx = carContext.applicationContext
    val places = PlacesStore(ctx)
    return CarPhoneTools.agent(
        listOf(
            AutoCarTimerTool(timerScope, onTimerEnd),
            ContactsSearchTool(ctx),
            // no ERI Telefono hand-off: another app signed with another key cannot be trusted with the call
            CarCallTool(carContext, CallTool(ctx, null)),
            CarNavigateTool(carContext, NavigateTool(ctx, AUTO_PLACES_HINT), { places.all() }, AUTO_PLACES_HINT),
            MediaControlTool(ctx),
            SetVolumeTool(ctx),
        ),
        app = "ERI Auto",
        page = AutoSetup.SETUP_PAGE,
    )
}

/** Where «casa» and «lavoro» are set (said from the car). */
const val AUTO_PLACES_HINT = "a auto ferma, sul telefono, in ERI Auto (Luoghi)"

/**
 * `set_timer` in the car. The server's `timer` card is the timer; this is its phone side. In the
 * car the phone is not on screen (Android drops the Clock intent), so the call itself keeps the
 * time: at the end ERI says it in the car. The answer stays honest — not `ok`, the Clock app is
 * not set — so the server keeps its end notification too.
 */
class AutoCarTimerTool(
    private val scope: CoroutineScope,
    private val onEnd: (String?) -> Unit,
) : DeviceTool {
    override val name = PhoneTimer.SPEC.name
    override val description = PhoneTimer.SPEC.description
    override val parameters = PhoneTimer.SPEC.parameters
    override val risk = Risk.LOW

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val (seconds, label) = PhoneTimer.parse(args) ?: return DeviceErrors.invalid("seconds mancante o fuori intervallo")
        // the server's end time when there is one: the card and the car end together
        val left = PhoneTimer.ref(args)?.let { ceil(it.endsAt - it.serverNow).toLong() }?.takeIf { it > 0 } ?: seconds.toLong()
        Log.i(CAR_TAG, "timer in auto: ${left}s")
        scope.launch {
            delay(left * 1000)
            onEnd(label)
        }
        return if (PhoneTimer.ref(args) != null) {
            DeviceToolResult.fail(IN_CAR)
        } else {
            DeviceToolResult.ok("timer di $seconds secondi: lo annuncio in auto quando finisce")
        }
    }

    companion object {
        /** The phone's answer the server reads (`set_timer` from the `timer` card). */
        const val IN_CAR = "in the car: ERI says aloud in the car call when it ends; the phone's Clock app is not set"
    }
}

/**
 * «Mando a Anna: arrivo tra 10 minuti. Confermi?» is said by the phone's system TTS on the car's
 * voice-guidance channel ([CarVoiceConfirmer.say]); the answer is heard by the call's own car
 * microphone and read by the server's speech-to-text (`POST /v1/app/transcribe`, nothing
 * stored). No words (offline, error) = the buttons on the car screen decide. In ERI Auto the only
 * action to confirm is a call.
 */
class CarCallVoiceConfirm(private val app: AutoContainer, private val speaker: CarVoiceConfirmer) : VoiceConfirmPort {
    private fun lang() = Locale.getDefault().language.ifBlank { "it" }

    override suspend fun say(text: String) = speaker.say(text)

    override suspend fun transcribe(wav: ByteArray): List<String> = runCatching {
        app.repository.transcribe().transcribe(wav, lang())
    }.onFailure { Log.i(CAR_TAG, "conferma a voce in auto: trascrizione non riuscita (${it::class.simpleName})") }
        .getOrNull()?.trim()?.takeIf { it.isNotEmpty() }?.let { listOf(it) }.orEmpty()
}
