// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import android.Manifest
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.RecordVoiceOver
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.assist.voice.speaker.EnrollmentProblem
import io.github.enricof64.eri.assist.voice.offline.PackStatus
import io.github.enricof64.eri.assist.voice.speaker.SpeakerModel
import io.github.enricof64.eri.assist.voice.speaker.TestSessionRecorder
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentPlan
import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentStep
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCondition
import io.github.enricof64.eri.shared.assist.voice.speaker.TestSessions
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch

private fun mb(bytes: Long) = "${(bytes + 524_288) / 1_048_576} MB"

private fun langName(l: String): Int? = when (l) {
    "it" -> R.string.speaker_lang_it
    "en" -> R.string.speaker_lang_en
    "fr" -> R.string.speaker_lang_fr
    "free" -> R.string.speaker_lang_free
    else -> null
}

@Composable private fun langLabel(l: String): String = langName(l)?.let { stringResource(it) } ?: l

private fun conditionText(c: SpeakerCondition): Int = when (c) {
    SpeakerCondition.NORMAL -> R.string.speaker_cond_normal
    SpeakerCondition.QUIET -> R.string.speaker_cond_quiet
    SpeakerCondition.LOUD -> R.string.speaker_cond_loud
    SpeakerCondition.FAR -> R.string.speaker_cond_far
    SpeakerCondition.NOISY -> R.string.speaker_cond_noisy
}

private fun problemText(p: EnrollmentProblem?): Int = when (p) {
    EnrollmentProblem.NO_MODEL -> R.string.speaker_p_no_model
    EnrollmentProblem.NO_MIC -> R.string.speaker_p_no_mic
    EnrollmentProblem.NOTHING_HEARD -> R.string.speaker_p_nothing
    EnrollmentProblem.TOO_SHORT -> R.string.speaker_p_short
    EnrollmentProblem.CLIPPING -> R.string.speaker_p_clip
    EnrollmentProblem.NOISY -> R.string.speaker_p_noise
    EnrollmentProblem.TOO_LITTLE_VOICE -> R.string.speaker_p_little
    EnrollmentProblem.INCOHERENT -> R.string.speaker_p_incoherent
    null -> R.string.speaker_p_short
}

/**
 * «Riconoscimento della mia voce» (docs/design/2026-12-08-voice-in-noise.md): ERI impara la TUA
 * voce per non farsi fermare né ingannare dalle voci intorno in un posto rumoroso. Sperimentale,
 * spento di default. L'impronta (solo numeri, mai audio) è biometrica: resta su questo telefono,
 * è di chi l'ha registrata e si cancella da qui. In fondo: «Registra sessione di test».
 */
@Composable
fun SpeakerVoiceCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val sv = ctx.container.speakerVoice
    val enabled by sv.enabled.collectAsStateWithLifecycle()
    val strict by sv.strict.collectAsStateWithLifecycle()
    val testMode by sv.testMode.collectAsStateWithLifecycle()
    val lockedUse by sv.lockedUse.collectAsStateWithLifecycle()
    val lockedPersonal by sv.lockedPersonal.collectAsStateWithLifecycle()
    val sessions by sv.testSessions.collectAsStateWithLifecycle()
    var busy by remember { mutableStateOf(setOf<String>()) }
    var sendMessage by remember { mutableStateOf<String?>(null) }
    val uiScope = rememberCoroutineScope()
    androidx.compose.runtime.LaunchedEffect(Unit) { sv.refreshSessions(); sv.retryPending() }
    val model by sv.model.collectAsStateWithLifecycle()
    val profile by sv.profile.collectAsStateWithLifecycle()
    var showConsent by remember { mutableStateOf(false) }
    var enrolling by remember { mutableStateOf<String?>(null) }   // language being enrolled
    var confirmDelete by remember { mutableStateOf(false) }
    val langs = profile?.languages.orEmpty()
    val haveProfile = profile?.isEmpty == false
    val ready = model == PackStatus.Installed && haveProfile

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.RecordVoiceOver, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.speaker_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(R.string.speaker_intro, assistantLabel()),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Spacer(Modifier.height(Space.md))
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.speaker_use), style = MaterialTheme.typography.bodyMedium)
                    Text(
                        if (ready) stringResource(R.string.speaker_use_on, assistantLabel()) else stringResource(R.string.speaker_use_off),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Switch(checked = enabled && ready, enabled = ready, onCheckedChange = { sv.setEnabled(it) })
            }

            Spacer(Modifier.height(Space.md))
            Text(stringResource(R.string.speaker_model), style = MaterialTheme.typography.labelLarge)
            when (val m = model) {
                PackStatus.Installed -> Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.speaker_model_installed, mb(SpeakerModel.BYTES)), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { sv.deleteModel() }) { Text(stringResource(R.string.speaker_remove)) }
                }
                is PackStatus.Downloading -> Column {
                    LinearProgressIndicator(progress = { m.fraction }, modifier = Modifier.fillMaxWidth())
                    Text(stringResource(R.string.speaker_downloading, mb(m.doneBytes), mb(SpeakerModel.BYTES)), style = MaterialTheme.typography.bodySmall)
                }
                is PackStatus.Waiting -> Text(m.message, style = MaterialTheme.typography.bodySmall)
                PackStatus.Verifying -> Text(stringResource(R.string.speaker_verifying), style = MaterialTheme.typography.bodySmall)
                is PackStatus.Failed -> Column {
                    Text(m.message, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                    OutlinedButton(onClick = { sv.downloadModel() }) { Text(stringResource(R.string.speaker_retry)) }
                }
                else -> Column {
                    Text(
                        stringResource(R.string.speaker_model_note, mb(SpeakerModel.BYTES), SpeakerModel.LICENSE),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    OutlinedButton(onClick = { sv.downloadModel() }) { Text(stringResource(R.string.speaker_download)) }
                }
            }

            Spacer(Modifier.height(Space.md))
            Text(stringResource(R.string.speaker_my_voice), style = MaterialTheme.typography.labelLarge)
            if (langs.isEmpty()) {
                Text(stringResource(R.string.speaker_not_recorded), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                langs.forEach { l ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val n = profile?.centroids?.count { it.lang == l } ?: 0
                        Text(stringResource(R.string.speaker_lang_recordings, langLabel(l), n), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                        TextButton(onClick = { sv.deleteLanguage(l) }) { Text(stringResource(R.string.speaker_drop)) }
                    }
                }
            }
            SpeakerSyncRow()
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(
                    enabled = model == PackStatus.Installed,
                    onClick = { if (profile == null) showConsent = true else enrolling = "" },
                ) { Text(stringResource(if (langs.isEmpty()) R.string.speaker_record else R.string.speaker_add)) }
            }
            if (model != PackStatus.Installed) {
                Text(stringResource(R.string.speaker_download_first), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            Spacer(Modifier.height(Space.md))
            Text(stringResource(R.string.speaker_sensitivity), style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                FilterChip(selected = !strict, onClick = { sv.setStrict(false) }, label = { Text(stringResource(R.string.speaker_standard)) })
                FilterChip(selected = strict, onClick = { sv.setStrict(true) }, label = { Text(stringResource(R.string.speaker_strict)) })
            }
            Text(
                stringResource(R.string.speaker_strict_note),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(Space.md))
            Text(stringResource(R.string.speaker_locked_title), style = MaterialTheme.typography.labelLarge)
            Text(
                stringResource(R.string.speaker_locked_note, assistantLabel()),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            val lockedOk = enabled && ready
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.speaker_locked_use), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                Switch(checked = lockedUse && lockedOk, enabled = lockedOk, onCheckedChange = { sv.setLockedUse(it) })
            }
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.speaker_locked_personal), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                Switch(checked = lockedPersonal && lockedUse && lockedOk, enabled = lockedOk && lockedUse, onCheckedChange = { sv.setLockedPersonal(it) })
            }
            if (!lockedOk) {
                Text(stringResource(R.string.speaker_locked_needs), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            if (profile != null) {
                Spacer(Modifier.height(Space.md))
                TextButton(onClick = { confirmDelete = true }) { Text(stringResource(R.string.speaker_delete_all), color = MaterialTheme.colorScheme.error) }
            }

            Spacer(Modifier.height(Space.md))
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.speaker_test_title), style = MaterialTheme.typography.bodyMedium)
                    Text(
                        stringResource(R.string.speaker_test_note, assistantLabel(), TestSessionRecorder.FOLDER),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Switch(checked = testMode, onCheckedChange = { sv.setTestMode(it) })
            }

            if (sessions.isNotEmpty()) {
                sendMessage?.let {
                    Spacer(Modifier.height(Space.sm))
                    Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                sessions.take(5).forEach { sess ->
                    Spacer(Modifier.height(Space.sm))
                    val size = android.text.format.Formatter.formatShortFileSize(ctx, sess.wavBytes + sess.logBytes)
                    Column(Modifier.fillMaxWidth()) {
                        Text(
                            stringResource(if (sess.uploaded) R.string.speaker_send_row_sent else R.string.speaker_send_row_pending, TestSessions.pretty(sess.stamp), size),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                            if (sess.uploaded) {
                                TextButton(enabled = sess.stamp !in busy, onClick = {
                                    busy = busy + sess.stamp; sendMessage = null
                                    uiScope.launch { sendMessage = sv.deleteSessionOnServer(sess.stamp); busy = busy - sess.stamp }
                                }) { Text(stringResource(R.string.speaker_send_delete_server)) }
                            }
                            TextButton(onClick = { sv.deleteSessionOnPhone(sess.stamp) }) {
                                Text(stringResource(R.string.speaker_send_delete_phone), color = MaterialTheme.colorScheme.error)
                            }
                        }
                    }
                }
            }
        }
    }

    if (showConsent) {
        AlertDialog(
            onDismissRequest = { showConsent = false },
            title = { Text(stringResource(R.string.speaker_consent_title)) },
            text = { Text(stringResource(R.string.speaker_consent_body, assistantLabel())) },
            confirmButton = { TextButton(onClick = { sv.giveConsent(); showConsent = false; enrolling = "" }) { Text(stringResource(R.string.speaker_consent_ok)) } },
            dismissButton = { TextButton(onClick = { showConsent = false }) { Text(stringResource(R.string.speaker_cancel)) } },
        )
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(R.string.speaker_delete_title)) },
            text = { Text(stringResource(R.string.speaker_delete_body)) },
            confirmButton = { TextButton(onClick = { sv.deleteProfile(); confirmDelete = false }) { Text(stringResource(R.string.speaker_delete_ok)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(R.string.speaker_cancel)) } },
        )
    }
    enrolling?.let { lang -> EnrollmentDialog(lang, firstLanguage = langs.isEmpty(), onClose = { enrolling = null }) }
}

@Composable
private fun EnrollmentDialog(initialLang: String, firstLanguage: Boolean, onClose: () -> Unit) {
    val ctx = LocalContext.current
    val sv = ctx.container.speakerVoice
    val scope = rememberCoroutineScope()
    var lang by remember { mutableStateOf(initialLang) }
    var stepIndex by remember { mutableIntStateOf(0) }
    var recording by remember { mutableStateOf(false) }
    var voicedMs by remember { mutableIntStateOf(0) }
    var message by remember { mutableStateOf<Int?>(null) }
    var messageDetail by remember { mutableStateOf<String?>(null) }
    val stop = remember { MutableStateFlow(false) }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }

    val steps: List<EnrollmentStep> = if (lang.isEmpty()) emptyList() else EnrollmentPlan.steps(lang, firstLanguage)
    val done = lang.isNotEmpty() && stepIndex >= steps.size

    AlertDialog(
        onDismissRequest = { if (!recording) onClose() },
        title = { Text(if (lang.isEmpty()) stringResource(R.string.speaker_which_language) else if (done) stringResource(R.string.speaker_done) else stringResource(R.string.speaker_step_title, stepIndex + 1, steps.size)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (lang.isEmpty()) {
                    Text(stringResource(R.string.speaker_which_language_body, assistantLabel()))
                    (EnrollmentPlan.SCRIPTED + "free").forEach { l ->
                        OutlinedButton(onClick = { lang = l; stepIndex = 0; message = null }, modifier = Modifier.fillMaxWidth()) { Text(langLabel(l)) }
                    }
                } else if (done) {
                    Text(stringResource(R.string.speaker_done_body))
                } else {
                    val st = steps[stepIndex]
                    Text(stringResource(if (st.script == null) R.string.speaker_free else conditionText(st.condition)), style = MaterialTheme.typography.bodyMedium)
                    st.script?.let { s -> Text(s.joinToString(" "), style = MaterialTheme.typography.bodyLarge) }
                    if (recording) {
                        LinearProgressIndicator(progress = { (voicedMs / 12_000f).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth())
                        Text(stringResource(R.string.speaker_listening, voicedMs / 1000), style = MaterialTheme.typography.bodySmall)
                    }
                    message?.let { Text(stringResource(it, messageDetail ?: ""), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                }
            }
        },
        confirmButton = {
            when {
                lang.isEmpty() -> Unit
                done -> TextButton(onClick = onClose) { Text(stringResource(R.string.speaker_close)) }
                recording -> TextButton(onClick = { stop.value = true }) { Text(stringResource(R.string.speaker_finished)) }
                else -> TextButton(onClick = {
                    if (!ctx.hasMicPermission()) { perm.launch(Manifest.permission.RECORD_AUDIO); message = R.string.speaker_grant_mic; return@TextButton }
                    stop.value = false; recording = true; voicedMs = 0; message = null; messageDetail = null
                    val st = steps[stepIndex]
                    scope.launch {
                        val r = sv.recordStep(st, stop = stop) { v, _ -> voicedMs = v }
                        recording = false
                        message = if (r.ok) null else problemText(r.problem)
                        messageDetail = r.detail
                        if (r.ok) stepIndex++
                    }
                }) { Text(stringResource(R.string.speaker_record_btn)) }
            }
        },
        dismissButton = {
            if (!recording && lang.isNotEmpty() && !done) {
                val st = steps[stepIndex]
                if (EnrollmentPlan.skippable(st)) TextButton(onClick = { stepIndex++; message = null }) { Text(stringResource(R.string.speaker_skip)) }
                else TextButton(onClick = onClose) { Text(stringResource(R.string.speaker_later)) }
            } else if (!recording) {
                TextButton(onClick = onClose) { Text(stringResource(R.string.speaker_cancel)) }
            }
        },
    )
}
