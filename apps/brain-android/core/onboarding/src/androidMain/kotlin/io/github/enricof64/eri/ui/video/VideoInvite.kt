// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.video

import io.github.enricof64.eri.ui.theme.BrainTheme
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.core.onboarding.generated.resources.*
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.video.VideoCallPrefs
import io.github.enricof64.eri.shared.video.VideoCallsApi
import io.github.enricof64.eri.shared.video.VideoCapability
import io.github.enricof64.eri.shared.video.VideoErrorKind
import io.github.enricof64.eri.shared.video.VideoErrors
import io.github.enricof64.eri.shared.video.VideoInviteText
import io.github.enricof64.eri.shared.video.VideoTtl
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.Space
import io.ktor.client.HttpClient
import kotlinx.coroutines.CancellationException
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import java.util.Locale

// Video-call invites, shared by ERI Phone and ERI Message. The UI shows nothing unless the server says
// `video_calls` is on (default: hidden, also offline). The links carry secrets: they are held in state only
// for the length of the dialog, never logged and never toasted.

/** What the person is doing: send the link to a number, put it in a message draft, or open the call as host. */
enum class VideoInviteMode { SEND, INSERT, HOST }

/** One invite in progress. [numbers] are the candidate mobile numbers (SEND); [name] and [contactRef] only label the link. */
class VideoInviteRequest(
    val mode: VideoInviteMode,
    val numbers: List<String> = emptyList(),
    val name: String? = null,
    val contactRef: String? = null,
)

/** The menu / button labels, so the apps need not import this module's resources. */
@Composable fun videoInviteLabel(): String = stringResource(Res.string.vc_invite_action)
@Composable fun videoStartLabel(): String = stringResource(Res.string.vc_start_action)

/** Whether the server offers video calls (false until known; refreshed per profile). */
@Composable
fun rememberVideoCapability(profiles: ProfileStore, http: HttpClient): VideoCapability {
    val st by profiles.state.collectAsStateWithLifecycle()
    val p = st.active
    var cap by remember(p?.id) { mutableStateOf(VideoCapability.OFF) }
    LaunchedEffect(p?.id, p?.serverUrl) {
        val prof = p ?: return@LaunchedEffect
        val token = profiles.token(prof.id) ?: return@LaunchedEffect
        cap = VideoCallsApi.capability(prof.serverUrl, token, http)
    }
    return cap
}

private fun errorText(k: VideoErrorKind): StringResource = when (k) {
    VideoErrorKind.OFFLINE -> Res.string.vc_err_offline
    VideoErrorKind.DISABLED -> Res.string.vc_err_disabled
    VideoErrorKind.EXPIRED -> Res.string.vc_err_expired
    VideoErrorKind.UNAUTHORIZED -> Res.string.vc_err_auth
    VideoErrorKind.INVALID -> Res.string.vc_err_invalid
    VideoErrorKind.SERVER -> Res.string.vc_err_server
}

private sealed interface Step {
    data object PickNumber : Step
    data object Creating : Step
    data class Failed(val kind: VideoErrorKind) : Step
    class Ready(val text: String) : Step   // the invite text holds the guest link: no toString
}

/**
 * The whole flow in dialogs. Pass the request to start it ([request] null = nothing shown). [onText] receives the
 * invite text in [VideoInviteMode.INSERT] (the caller puts it in the message input; the person presses send).
 */
@Composable
fun VideoInviteDialogs(
    request: VideoInviteRequest?,
    capability: VideoCapability,
    profiles: ProfileStore,
    http: HttpClient,
    onDone: () -> Unit,
    onText: (String) -> Unit = {},
) {
    if (request == null || !capability.enabled) return
    val ctx = LocalContext.current
    val prefs = remember { VideoCallPrefs(PrefsKeyValueStorage(ctx)) }
    var number by remember(request) { mutableStateOf(request.numbers.singleOrNull()) }
    var attempt by remember(request) { mutableStateOf(0) }
    var step by remember(request) {
        mutableStateOf<Step>(if (request.mode == VideoInviteMode.SEND && request.numbers.size > 1) Step.PickNumber else Step.Creating)
    }
    if (request.mode == VideoInviteMode.SEND && request.numbers.isEmpty()) {
        Notice(stringResource(Res.string.vc_no_number), onDone); return
    }

    LaunchedEffect(request, attempt, step is Step.Creating) {
        if (step !is Step.Creating) return@LaunchedEffect
        val prof = profiles.state.value.active
        val token = prof?.let { profiles.token(it.id) }
        if (prof == null || token == null) { step = Step.Failed(VideoErrorKind.UNAUTHORIZED); return@LaunchedEffect }
        try {
            val call = VideoCallsApi(prof.serverUrl, token, http)
                .create(prefs.request(capability, title = request.name, contactRef = request.contactRef))
            when (request.mode) {
                VideoInviteMode.HOST -> {
                    val url = call.hostUrl
                    if (url != null && ctx.openBrowser(url)) onDone() else step = Step.Failed(VideoErrorKind.SERVER)
                }
                else -> {
                    val guest = call.guestUrl
                    if (guest == null) { step = Step.Failed(VideoErrorKind.SERVER); return@LaunchedEffect }
                    val text = VideoInviteText.compose(Locale.getDefault().language, guest)
                    if (request.mode == VideoInviteMode.INSERT) { onText(text); onDone() } else step = Step.Ready(text)
                }
            }
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            step = Step.Failed(VideoErrors.kind(e))
        }
    }

    when (val s = step) {
        Step.PickNumber -> AlertDialog(
            onDismissRequest = onDone,
            title = { Text(stringResource(Res.string.vc_which_number)) },
            text = { Column { request.numbers.forEach { n -> TextButton({ number = n; step = Step.Creating }, Modifier.fillMaxWidth()) { Text(n) } } } },
            confirmButton = {},
            dismissButton = { TextButton(onDone) { Text(stringResource(Res.string.vc_cancel)) } },
        )
        Step.Creating -> AlertDialog(
            onDismissRequest = onDone,
            text = { Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                CircularProgressIndicator(); Text(stringResource(Res.string.vc_creating)) } },
            confirmButton = {},
            dismissButton = { TextButton(onDone) { Text(stringResource(Res.string.vc_cancel)) } },
        )
        is Step.Failed -> AlertDialog(
            onDismissRequest = onDone,
            text = { Text(stringResource(errorText(s.kind))) },
            confirmButton = { if (s.kind != VideoErrorKind.DISABLED) TextButton({ attempt++; step = Step.Creating }) { Text(stringResource(Res.string.vc_retry)) } },
            dismissButton = { TextButton(onDone) { Text(stringResource(Res.string.vc_cancel)) } },
        )
        is Step.Ready -> {
            val n = number.orEmpty()
            val wa = remember { ctx.whatsAppPackage() }
            val copiedMsg = stringResource(Res.string.vc_copied)
            AlertDialog(
                onDismissRequest = onDone,
                title = { Text(stringResource(Res.string.vc_send_via)) },
                text = { Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Text(stringResource(Res.string.vc_send_hint), style = MaterialTheme.typography.bodySmall)
                    TextButton({ ctx.sendSms(n, s.text); onDone() }, Modifier.fillMaxWidth()) { Text(stringResource(Res.string.vc_sms)) }
                    if (wa != null) TextButton({ ctx.sendWhatsApp(wa, n, s.text); onDone() }, Modifier.fillMaxWidth()) { Text(stringResource(Res.string.vc_whatsapp)) }
                    TextButton({ ctx.copy(s.text); Toast.makeText(ctx, copiedMsg, Toast.LENGTH_SHORT).show(); onDone() }, Modifier.fillMaxWidth()) { Text(stringResource(Res.string.vc_copy)) }
                } },
                confirmButton = {},
                dismissButton = { TextButton(onDone) { Text(stringResource(Res.string.vc_cancel)) } },
            )
        }
    }
}

@Composable
private fun Notice(text: String, onDone: () -> Unit) = AlertDialog(
    onDismissRequest = onDone, text = { Text(text) },
    confirmButton = { TextButton(onDone) { Text(stringResource(Res.string.vc_cancel)) } },
)

/** SMS composer with the text prefilled: `ACTION_SENDTO` opens the compose screen, it never sends. */
internal fun Context.sendSms(number: String, text: String) {
    val i = Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", number, null)).putExtra("sms_body", text)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { startActivity(i) }
}

/** WhatsApp chat with the text prefilled (`wa.me` with the package pinned): the person presses send. */
internal fun Context.sendWhatsApp(pkg: String, number: String, text: String) {
    val uri = Uri.parse("https://wa.me/${VideoInviteText.waDigits(number)}").buildUpon().appendQueryParameter("text", text).build()
    runCatching { startActivity(Intent(Intent.ACTION_VIEW, uri).setPackage(pkg).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** The first installed WhatsApp (needs the app's `<queries>` entry on Android 11+; absent = not offered). */
internal fun Context.whatsAppPackage(): String? = listOf("com.whatsapp", "com.whatsapp.w4b").firstOrNull {
    runCatching { packageManager.getPackageInfo(it, 0) }.isSuccess
}

private fun Context.copy(text: String) {
    (getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)?.setPrimaryClip(ClipData.newPlainText("", text))
}

/** The host's page in the system browser (the call UI is the server's web page). Only https. */
internal fun Context.openBrowser(url: String): Boolean {
    if (!url.startsWith("https://")) return false
    return runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); true
    }.getOrDefault(false)
}

/**
 * Settings card: link lifetime, E2EE (locked on unless the server allows turning it off), recording (off by default).
 * Draws nothing when the server does not offer video calls.
 */
@Composable
fun VideoCallsSettingsCard(capability: VideoCapability, modifier: Modifier = Modifier) {
    if (!capability.enabled) return
    val ctx = LocalContext.current
    val prefs = remember { VideoCallPrefs(PrefsKeyValueStorage(ctx)) }
    var ttl by remember { mutableStateOf(prefs.ttl) }
    var e2eeOff by remember { mutableStateOf(prefs.e2eeOff) }
    var rec by remember { mutableStateOf(prefs.recordingHost) }
    SectionCard(title = stringResource(Res.string.vc_settings_title), icon = Icons.Rounded.Videocam, accent = BrainTheme.colors.aqua, modifier = modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(stringResource(Res.string.vc_settings_ttl), style = MaterialTheme.typography.bodyLarge)
            val labels = listOf(stringResource(Res.string.vc_ttl_1h), stringResource(Res.string.vc_ttl_24h), stringResource(Res.string.vc_ttl_7d))
            BrainSegmented(labels, VideoTtl.entries.indexOf(ttl), onSelect = { i -> ttl = VideoTtl.entries[i]; prefs.ttl = ttl })
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.vc_settings_e2ee), style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(if (capability.e2eeOffAllowed) Res.string.vc_settings_e2ee_optional else Res.string.vc_settings_e2ee_on),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                // on = encrypted; the switch can only be flipped when the server allows it
                Switch(checked = !(capability.e2eeOffAllowed && e2eeOff), enabled = capability.e2eeOffAllowed,
                    onCheckedChange = { on -> e2eeOff = !on; prefs.e2eeOff = !on })
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.vc_settings_recording), style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(if (rec) Res.string.vc_settings_recording_host else Res.string.vc_settings_recording_off),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Switch(checked = rec, onCheckedChange = { rec = it; prefs.recordingHost = it })
            }
        }
    }
}
