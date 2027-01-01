// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The smallest a tap target is (48 dp). */
private val Target = 48.dp

/**
 * «Syncing stopped»: the set of deletions the engine holds, the reason in plain words, and two answers. Restore is the filled button (the safe
 * one); Confirm is outlined and asks a second time, naming the number. The set on screen is the one answered for: when the engine holds another
 * one (the status is read every 2 seconds) the list is redrawn, a half-made confirmation is dropped and the person is told.
 * [onAnswer] runs the engine (off the UI thread) and returns how it ended.
 */
@Composable
fun MassDeletePanel(m: MassDelete, t: MassTexts, onAnswer: (MassAnswer) -> MassOutcome) {
    var sure by remember(m.digest) { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var seen by remember { mutableStateOf(m.digest) }
    LaunchedEffect(m.digest) {
        if (seen != m.digest) { note = t.changed; seen = m.digest }
    }
    val scope = rememberCoroutineScope()
    fun answer(a: MassAnswer) {
        busy = true; note = t.working
        scope.launch {
            val o = withContext(Dispatchers.IO) { onAnswer(a) }
            busy = false
            note = when (o) {
                MassOutcome.APPLIED -> t.applied
                MassOutcome.HELD_AGAIN -> t.heldAgain
                MassOutcome.CHANGED -> t.changed
                MassOutcome.BUSY -> t.busy
                MassOutcome.VOLUME_LOST -> t.volumeLost
                MassOutcome.FAILED -> t.failed
            }
        }
    }
    val (shown, more) = MassDeleteView.listed(m)
    Column(Modifier.fillMaxWidth().padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(t.title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
        Text(t.headline(m), style = MaterialTheme.typography.titleSmall)
        if (m.percent > 0) Text(t.share.replace("%1", m.percent.toString()) + " " + t.reason(m), style = MaterialTheme.typography.bodyMedium)
        else Text(t.reason(m), style = MaterialTheme.typography.bodyMedium)
        Column(Modifier.semantics { contentDescription = t.listLabel }, verticalArrangement = Arrangement.spacedBy(2.dp)) {
            shown.forEach { p ->
                val n = if (p.isDir) "  (" + t.folderFiles.replace("%1", p.files.toString()) + ")" else ""
                Text(MassDeleteView.elide(p.path) + n, style = MaterialTheme.typography.bodySmall)
            }
            if (more > 0) Text(t.more.replace("%1", more.toString()), style = MaterialTheme.typography.bodySmall)
        }
        // restore first, and filled: it is the answer that loses nothing
        Button({ answer(MassAnswer.Restore(m.digest)) }, Modifier.fillMaxWidth().heightIn(min = Target), enabled = !busy) { Text(t.restore) }
        Text(t.restoreHint, style = MaterialTheme.typography.bodySmall)
        OutlinedButton(
            { sure = true }, Modifier.fillMaxWidth().heightIn(min = Target), enabled = !busy,
            colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error),
        ) { Text(t.confirm) }
        Text(t.confirmHint, style = MaterialTheme.typography.bodySmall)
        note?.let { Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
    }
    if (sure) AlertDialog(
        onDismissRequest = { sure = false },
        title = { Text(t.sureTitle.replace("%1", m.count.toString()), Modifier.semantics { heading() }) },
        text = { Text(t.sureBody.replace("%1", m.count.toString())) },
        confirmButton = {
            Button(
                { sure = false; answer(MassAnswer.Confirm(m.digest)) }, Modifier.heightIn(min = Target),
                colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError),
            ) { Text(t.sureDo.replace("%1", m.count.toString())) }
        },
        dismissButton = { TextButton({ sure = false }, Modifier.heightIn(min = Target)) { Text(t.sureBack) } },
    )
}
