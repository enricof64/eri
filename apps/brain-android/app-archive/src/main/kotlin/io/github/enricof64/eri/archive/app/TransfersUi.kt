// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.upload.UploadWork
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.UploadJob
import kotlinx.coroutines.launch

/**
 * One list of what is going up to ERI Files (spec 1000.2, screen 7): waiting, running, done, or stopped with the reason in a sentence,
 * and one «Try again». The queue lives on in the background; this screen only shows it and takes the person's three answers.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TransfersScreen(app: ArchiveContainer, back: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val profile = profiles.active
    val uploads = remember(profile) { profile?.let { app.erifSession(it)?.uploads } }
    BackHandler(onBack = back)
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.transfers_title), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
        if (uploads == null || profile == null) {
            Text(stringResource(R.string.transfers_not_connected), style = MaterialTheme.typography.bodyLarge)
        } else {
            val jobs by uploads.jobs.collectAsStateWithLifecycle()
            val rows = remember(jobs) { ErifWrite.order(jobs) }
            if (rows.isEmpty()) {
                Text(stringResource(R.string.transfers_empty), style = MaterialTheme.typography.bodyLarge)
            } else {
                if (rows.any { ErifWrite.canRetry(it) }) {
                    Button({ rows.filter { ErifWrite.canRetry(it) }.forEach { uploads.retry(it.localId) }; UploadWork.kick(ctx, profile.id) }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) {
                        Text(stringResource(R.string.transfers_retry_all))
                    }
                }
                LazyColumn(Modifier.fillMaxWidth().weight(1f), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    items(rows, key = { it.localId }) { j ->
                        JobRow(
                            j,
                            retry = { uploads.retry(j.localId); UploadWork.kick(ctx, profile.id) },
                            stop = { scope.launch { uploads.cancel(j.localId) } },
                            remove = { uploads.dismiss(j.localId) },
                        )
                    }
                }
            }
        }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun JobRow(j: UploadJob, retry: () -> Unit, stop: () -> Unit, remove: () -> Unit) {
    val status = ErifWrite.status(j)
    val progress = ErifWrite.progress(j)
    val pct = stringResource(R.string.erif_percent, (progress * 100).toInt())
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(FilePath.name(j.request.path), style = MaterialTheme.typography.titleMedium)
        // the sentence says the state in words: colour or a bar never carry it alone
        Text(stringResource(statusText(status)), style = MaterialTheme.typography.bodyLarge)
        if (status == ErifWrite.Status.RUNNING || status == ErifWrite.Status.WAITING) {
            LinearProgressIndicator(
                progress = { progress },
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = pct; progressBarRangeInfo = ProgressBarRangeInfo(progress, 0f..1f) },
            )
        }
        if (status == ErifWrite.Status.FAILED) Text(stringResource(whyText(ErifWrite.why(j.blocked))), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (ErifWrite.canRetry(j)) OutlinedButton(retry, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.transfers_retry)) }
            if (!j.terminal && ErifWrite.canDismiss(j)) OutlinedButton(stop, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_stop)) }
            if (j.terminal || j.state == io.github.enricof64.eri.files.UploadState.BLOCKED) OutlinedButton(remove, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.transfers_remove)) }
        }
    }
}

private fun statusText(s: ErifWrite.Status): Int = when (s) {
    ErifWrite.Status.WAITING -> R.string.transfers_waiting
    ErifWrite.Status.RUNNING -> R.string.transfers_running
    ErifWrite.Status.CHECKING -> R.string.transfers_checking
    ErifWrite.Status.DONE -> R.string.transfers_done
    ErifWrite.Status.STOPPED -> R.string.transfers_stopped
    ErifWrite.Status.FAILED -> R.string.transfers_failed
}

private fun whyText(w: ErifWrite.Why): Int = when (w) {
    ErifWrite.Why.CONFLICT -> R.string.transfers_why_conflict
    ErifWrite.Why.NAME -> R.string.transfers_why_name
    ErifWrite.Why.QUOTA -> R.string.transfers_why_quota
    ErifWrite.Why.TOO_LARGE -> R.string.transfers_why_too_large
    ErifWrite.Why.SIGN_IN -> R.string.transfers_why_sign_in
    ErifWrite.Why.DENIED -> R.string.transfers_why_denied
    ErifWrite.Why.EXPIRED -> R.string.transfers_why_expired
    ErifWrite.Why.GAVE_UP -> R.string.transfers_why_gave_up
    ErifWrite.Why.OTHER -> R.string.transfers_why_other
}
