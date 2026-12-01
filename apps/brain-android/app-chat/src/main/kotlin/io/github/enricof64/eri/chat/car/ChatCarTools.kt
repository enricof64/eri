// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.car

import android.content.Context
import android.util.Log
import androidx.car.app.CarContext
import io.github.enricof64.eri.assist.car.CAR_TAG
import io.github.enricof64.eri.assist.car.CarCallTool
import io.github.enricof64.eri.assist.car.CarNavigateTool
import io.github.enricof64.eri.assist.car.CarVoiceConfirmer
import io.github.enricof64.eri.assist.device.CalendarCreateTool
import io.github.enricof64.eri.assist.device.CalendarEventsTool
import io.github.enricof64.eri.assist.device.CallTool
import io.github.enricof64.eri.assist.device.ContactsSearchTool
import io.github.enricof64.eri.assist.device.EriNotificationListener
import io.github.enricof64.eri.assist.device.MediaControlTool
import io.github.enricof64.eri.assist.device.NavigateTool
import io.github.enricof64.eri.assist.device.PlacesStore
import io.github.enricof64.eri.assist.device.ReadNotificationsTool
import io.github.enricof64.eri.assist.device.SendSmsTool
import io.github.enricof64.eri.assist.device.SetVolumeTool
import io.github.enricof64.eri.assist.location.AndroidLocationSource
import io.github.enricof64.eri.assist.location.LocationSharePrefs
import io.github.enricof64.eri.chat.ChatContainer
import io.github.enricof64.eri.chat.ClockTimer
import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.assist.voice.VoiceConfirmPort
import io.github.enricof64.eri.shared.device.CurrentLocationTool
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.util.Locale
import kotlin.math.ceil

/**
 * SPEC §172: the phone tools of the car call, built from the implementations
 * Second Brain's pill uses (core/assist `assist.device`), in
 * [CarPhoneTools.ORDER]. Calls and navigation go through the car
 * ([CarCallTool], [CarNavigateTool]); the rest runs on the phone, where
 * nothing needs an activity on screen. [timerScope] lives as long as the car
 * session; [onTimerEnd] says the end aloud in the car.
 */
fun chatCarAgent(
    carContext: CarContext,
    app: ChatContainer,
    timerScope: CoroutineScope,
    onTimerEnd: (String?) -> Unit,
): DeviceAgent {
    val ctx = carContext.applicationContext
    val places = PlacesStore(ctx)
    return CarPhoneTools.agent(
        listOf(
            CarTimerTool(ctx, timerScope, onTimerEnd),
            ContactsSearchTool(ctx),
            SendSmsTool(ctx),
            CarCallTool(carContext, CallTool(ctx, io.github.enricof64.eri.chat.BuildConfig.PHONE_PACKAGE)),
            CalendarEventsTool(ctx),
            CalendarCreateTool(ctx),
            CarNavigateTool(carContext, NavigateTool(ctx, CHAT_PLACES_HINT), { places.all() }, CHAT_PLACES_HINT),
            MediaControlTool(ctx),
            SetVolumeTool(ctx),
            ReadNotificationsTool(ctx, ChatNotificationListener::class.java),
            carLocationTool(ctx, app),
        ),
    )
}

/** Where ERI Chat's «casa» and «lavoro» are set (said from the car). */
const val CHAT_PLACES_HINT = "a auto ferma, sul telefono, in ${CarPhoneTools.SETUP_PAGE} (Luoghi)"

/**
 * ERI Chat's notification listener (SPEC §172): the system page «Accesso alle
 * notifiche» lists it; the logic is the shared [EriNotificationListener].
 */
class ChatNotificationListener : EriNotificationListener()

/**
 * `current_location` in the car: the person is talking to ERI right now, so
 * the read is «in use» even though no ERI Chat screen is on the phone. The
 * profile's «Condividi la posizione» switch still decides; a missing
 * permission is not asked at the wheel ([CarPhoneTools.permissionMessage]).
 */
private fun carLocationTool(context: Context, app: ChatContainer): CurrentLocationTool = CurrentLocationTool(
    reader = PhoneLocationReader(AndroidLocationSource(context), nowMs = { System.currentTimeMillis() }),
    enabled = { LocationSharePrefs(context).enabled(app.profiles.state.value.active?.id) },
)

/**
 * `set_timer` in the car (SPEC §33 + §172). The server's `timer` card is the
 * timer; this is its phone side. With ERI Chat on the phone's screen the
 * Clock app's timer is set as in the chat. In the car the phone is not on
 * screen (Android drops the Clock intent), so the call itself keeps the time:
 * at the end ERI says it in the car. The answer stays honest — not `ok`, the
 * Clock is not set — so the server keeps its end notification too.
 */
class CarTimerTool(
    private val context: Context,
    private val scope: CoroutineScope,
    private val onEnd: (String?) -> Unit,
) : DeviceTool {
    override val name = PhoneTimer.SPEC.name
    override val description = PhoneTimer.SPEC.description
    override val parameters = PhoneTimer.SPEC.parameters
    override val risk = Risk.LOW

    override suspend fun execute(args: JsonObject): DeviceToolResult {
        val (seconds, label) = PhoneTimer.parse(args) ?: return DeviceErrors.invalid("seconds mancante o fuori intervallo")
        if (ClockTimer.appInForeground()) {
            val error = ClockTimer.start(context, seconds, label)
            return if (error == null) DeviceToolResult.ok("timer di $seconds secondi avviato") else DeviceToolResult.fail(error)
        }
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

        /** What ERI says in the car when it ends. */
        fun endText(label: String?): String =
            label?.trim()?.takeIf { it.isNotEmpty() }?.let { "Il timer «$it» è finito." } ?: "Il timer è finito."
    }
}

/**
 * SPEC §82 in the car call: «Mando a Anna: arrivo tra 10 minuti. Confermi?»
 * is said by the phone's system TTS on the car's voice-guidance channel
 * ([CarVoiceConfirmer.say]); the answer is heard by the call's own car
 * microphone and read by the server's speech-to-text (`POST /v1/app/transcribe`,
 * nothing stored). No words (offline, error) = the buttons on the car screen decide.
 */
class CarCallVoiceConfirm(private val app: ChatContainer, private val speaker: CarVoiceConfirmer) : VoiceConfirmPort {
    private fun lang() = Locale.getDefault().language.ifBlank { "it" }

    override suspend fun say(text: String) = speaker.say(text)

    override suspend fun transcribe(wav: ByteArray): List<String> = runCatching {
        app.repository.transcribe().transcribe(wav, lang())
    }.onFailure { Log.i(CAR_TAG, "conferma a voce in auto: trascrizione non riuscita (${it::class.simpleName})") }
        .getOrNull()?.trim()?.takeIf { it.isNotEmpty() }?.let { listOf(it) }.orEmpty()
}
