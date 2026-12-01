// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.eri

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.assist.voice.ServerDictation
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.TasksContainer
import java.util.Locale
import io.github.enricof64.eri.family.ChatHandoff

/**
 * «Chiedi a ERI» on a task: opens ERI Chat on a NEW chat with a request about
 * the task already in the composer (`brain://chat` + `EXTRA_TEXT`, explicit
 * package). The request names the task by its ref («[a1b2c3]»), the handle
 * ERI's task tools use, so «break into subtasks» ends with task_add(parent=…)
 * and the subtasks come back here with the next sync. Nothing is sent for the
 * person: they read it and press send.
 */
object AskEri {
    fun open(context: Context, chatPackage: String, draft: String): Boolean = ChatHandoff.open(context, chatPackage, draft)

    /** `<server>/app/eri-chat/`, where the server publishes ERI Chat. */
    fun downloadPage(serverUrl: String): String = ChatHandoff.downloadPage(serverUrl)
}

/**
 * Voice quick add «via the pill»: Second Brain's Assist (the pill hears the
 * request and ERI's `task_add` writes it; it shows up here with the next sync).
 * The orb itself dictates with ERI's own STT (rememberTaskDictation).
 */
object Voice {
    /** Second Brain's trampoline (androidApp `assist.AssistLaunchActivity`), as in ERI Chat's widget. */
    const val ACTION_START_ASSIST = "io.github.enricof64.eri.action.START_ASSIST"
    private const val SECOND_BRAIN_ASSIST = "io.github.enricof64.eri.assist.AssistLaunchActivity"

    fun pillIntent(context: Context, secondBrainPackage: String): Intent? {
        val i = Intent(ACTION_START_ASSIST).setComponent(ComponentName(secondBrainPackage, SECOND_BRAIN_ASSIST))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return i.takeIf {
            runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false)
        }
    }

    /** What the orb does on a tap (pure: unit-tested). Never a system/Google recogniser (SPEC 445). */
    fun route(recording: Boolean, online: Boolean, pillAvailable: Boolean): VoiceRoute = when {
        recording || online -> VoiceRoute.TOGGLE // ERI's STT on the server: record locally, transcribe there
        pillAvailable -> VoiceRoute.PILL // offline: ERI Brain's pill has the on-device STT (sherpa-onnx)
        else -> VoiceRoute.UNAVAILABLE
    }
}

enum class VoiceRoute { TOGGLE, PILL, UNAVAILABLE }

/** Dictation for the quick-add orb: ERI's own STT ([ServerDictation]), ends when the screen leaves. */
@Composable
fun rememberTaskDictation(app: TasksContainer, onText: (String) -> Unit): ServerDictation {
    val context = LocalContext.current
    val latest by rememberUpdatedState(onText)
    val d = remember {
        ServerDictation(
            context = context,
            online = { app.reachability.online() },
            transcribeWav = { wav, lang -> app.repository.transcribe().transcribe(wav, lang) },
            openLive = { lang ->
                try {
                    app.repository.transcribe().openLive(lang)
                } catch (e: BrainApiException) {
                    null // an older server without the socket, or no network: falls back without partials
                }
            },
            lang = { Locale.getDefault().language.takeIf { it.length == 2 } },
            onText = { t -> latest(t) },
        )
    }
    DisposableEffect(d) { onDispose { d.close() } }
    return d
}
