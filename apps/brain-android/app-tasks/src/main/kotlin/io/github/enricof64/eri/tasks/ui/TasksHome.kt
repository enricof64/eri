// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import android.text.format.DateUtils
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.tasks.BuildConfig
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.eri.Voice
import io.github.enricof64.eri.tasks.eri.VoiceRoute
import io.github.enricof64.eri.tasks.eri.rememberTaskDictation
import io.github.enricof64.eri.tasks.screens.TasksHomeScreen
import io.github.enricof64.eri.tasks.screens.TasksHomeSlots
import io.github.enricof64.eri.tasks.screens.TasksHomeVoice
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.rememberWithMic
import kotlinx.coroutines.flow.StateFlow
import java.util.UUID

/**
 * The app once a profile exists, on Android: the shared [TasksHomeScreen] with the phone's pieces in its slots: the back
 * button, the token banner, ERI's own dictation (microphone permission, Toasts, the offline voice pill of ERI Brain), the editor
 * and the settings hosts, the way a `brain://` link of the Work list opens.
 */
@Composable
fun TasksHome(
    app: TasksContainer,
    profile: Profile,
    vm: TasksViewModel,
    account: AccountViewModel,
    assistantName: String,
    openTask: StateFlow<String?>,
    onOpenTaskHandled: () -> Unit,
    openLink: StateFlow<String?>,
    onOpenLinkHandled: () -> Unit,
    quickRequests: StateFlow<String?>,
    onQuickHandled: () -> Unit,
) {
    val tasks = remember(profile.id) { app.tasksFor(profile.id) }
    val shop = viewModel(key = "shop-${profile.id}") {
        ShoppingViewModel(tasks.store, remote = { app.apiFor(profile.id) }, newId = { UUID.randomUUID().toString() })
    }
    val items = viewModel(key = "items-${profile.id}") {
        ItemsViewModel(tasks.store,
            tickets = { app.api()?.takeIf { app.reachability.online() }?.items(type = "ticket") ?: throw BrainApiException(0, "network", "offline") },
            projects = { app.api()?.takeIf { app.reachability.online() }?.itemProjects() ?: throw BrainApiException(0, "network", "offline") })
    }
    val slots =
        TasksHomeSlots(
            backHandler = { onBack -> BackHandler(onBack = onBack) },
            withBanner = { content -> WithTokenBanner(account) { content() } },
            uriHandler = { rememberSecondBrainUriHandler() },
            voice = { online, onHeard -> rememberHomeVoice(app, online, onHeard) },
            editor = { id, onClose ->
                val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
                TaskEditor(app, vm, id, assistantName, online, onClose = onClose)
            },
            settings = { onBack ->
                val status by tasks.sync.status.collectAsStateWithLifecycle()
                val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
                SettingsScreen(app, profile, vm, account, tasks.sync, status, online, onBack)
            },
        )
    TasksHomeScreen(
        profileKey = profile.id, store = tasks.store, vm = vm, shop = shop,
        syncStatus = tasks.sync.status, syncNow = { force -> tasks.sync.syncNow(force) },
        onlineFlow = app.reachability.onlineFlow, api = { app.api() }, listApi = app.screenApi, afterChange = app::afterChange,
        appName = stringResource(R.string.app_name), assistantName = assistantName,
        relativeAgo = { last ->
            DateUtils.getRelativeTimeSpanString(last, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
        },
        openTask = openTask, onOpenTaskHandled = onOpenTaskHandled, openLink = openLink, onOpenLinkHandled = onOpenLinkHandled,
        quickRequests = quickRequests, onQuickHandled = onQuickHandled, slots = slots, items = items,
    )
}

/**
 * Dictation into the line with ERI's OWN speech-to-text (SPEC 445): local recording, transcribed by the server (whisper), so the
 * parse chips show what was heard. Never the phone's recogniser (Google). Offline: ERI Brain's pill, which has the on-device STT.
 */
@Composable
private fun rememberHomeVoice(app: TasksContainer, online: Boolean, onHeard: (String) -> Unit): TasksHomeVoice {
    val ctx = LocalContext.current
    val voiceUnavailable = stringResource(R.string.voice_unavailable)
    val micDenied = stringResource(R.string.mic_denied)
    val dictNoSpeech = stringResource(R.string.dictation_no_speech)
    val dictMic = stringResource(R.string.mic_unavailable)
    val dictFailed = stringResource(R.string.dictation_failed)
    val dictation = rememberTaskDictation(app, onHeard)
    val dictState by dictation.state.collectAsStateWithLifecycle()
    val orbMode = when (dictState.phase) {
        DictationPhase.RECORDING -> OrbMode.LISTENING
        DictationPhase.TRANSCRIBING -> OrbMode.THINKING
        DictationPhase.IDLE -> if (dictState.error != null) OrbMode.ERROR else OrbMode.IDLE
    }
    LaunchedEffect(dictState.error) {
        val msg = when (dictState.error) {
            null -> return@LaunchedEffect
            DictationError.NO_SPEECH -> dictNoSpeech
            DictationError.MIC -> dictMic
            DictationError.OFFLINE -> voiceUnavailable
            DictationError.FAILED -> dictFailed
        }
        android.widget.Toast.makeText(ctx, msg, android.widget.Toast.LENGTH_LONG).show()
        dictation.clearError()
    }
    val withMic = rememberWithMic { android.widget.Toast.makeText(ctx, micDenied, android.widget.Toast.LENGTH_LONG).show() }
    val pill = { Voice.pillIntent(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val dictate: () -> Unit = {
        val p = pill()
        when (Voice.route(recording = dictState.phase == DictationPhase.RECORDING, online = online, pillAvailable = p != null)) {
            VoiceRoute.TOGGLE -> withMic { dictation.toggle() }
            VoiceRoute.PILL -> p?.let { ctx.startActivity(it) }
            VoiceRoute.UNAVAILABLE -> android.widget.Toast.makeText(ctx, voiceUnavailable, android.widget.Toast.LENGTH_LONG).show()
        }
    }
    // long press on the orb: ERI's voice pill (Second Brain), which adds the task itself
    val pillLong: (() -> Unit)? = pill()?.let { { runCatching { ctx.startActivity(it) }; Unit } }
    return TasksHomeVoice(orbMode, dictate, pillLong)
}
