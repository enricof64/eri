// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.layout.Column
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.sections.ApiCallsBackend
import io.github.enricof64.eri.brainshell.sections.CallsController
import io.github.enricof64.eri.calls.CallSettings
import io.github.enricof64.eri.calls.CallsWork
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import io.github.enricof64.eri.brainshell.sections.CallsScreen as SharedCallsScreen

/**
 * Chiamate is `:core:brainshell`'s `CallsScreen` (SPEC 604); this is Android's part: the view model that holds its controller, the import of
 * the recordings (a folder of the phone, its settings and warnings) that the screen shows above the list, and how dates read here.
 */
class CallsViewModel(app: AppContainer, private val ctx: android.app.Application) : SectionViewModel(app) {
    val controller = CallsController(
        ApiCallsBackend { repo.api() }, viewModelScope,
        scan = { runCatching { CallsWork.runOnce(ctx) }; CallSettings.get(ctx).lastScanResult },
    )

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(list: List<CallRecord>, selected: CallRecord? = null, createdTasks: Set<String> = emptySet()) =
        controller.preview(list, selected, createdTasks)
}

@Composable
fun CallsScreen() {
    val ctx = LocalContext.current
    val vm = viewModel { CallsViewModel(ctx.container, ctx.applicationContext as android.app.Application) }
    SharedCallsScreen(
        vm.controller,
        importStatus = { scanning, onScan -> ImportStatus(scanning, onScan) },
        dayLabel = { ItFormat.relativeDay(it) },
        timeLabel = { ItFormat.time(it) },
        onOpenContact = SectionNav::openContact,
    )
}

@Composable
private fun ImportStatus(scanning: Boolean, onScan: () -> Unit) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val s = remember { CallSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val text = remember(rev) {
        when {
            !s.importEnabled -> res.getString(R.string.calls_imp_off)
            s.treeUri == null -> res.getString(R.string.calls_imp_folder)
            else -> listOfNotNull(
                s.lastScanAt.takeIf { it > 0 }?.let { res.getString(R.string.calls_imp_last, SimpleDateFormat("d MMM HH:mm" /* i18n-ok: date pattern */, Locale.getDefault()).format(Date(it))) },
                s.lastScanResult,
                if (s.wifiOnly) res.getString(R.string.calls_imp_wifi) else null,
            ).joinToString(" · ").ifBlank { res.getString(R.string.calls_imp_never) }
        }
    }
    val warning = remember(rev) { s.recorderWarning }
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            if (s.importEnabled && s.treeUri != null) {
                if (scanning) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                else TextButton(onClick = onScan) { Text(stringResource(R.string.calls_imp_scan)) }
            }
        }
        warning?.let {
            Surface(shape = MaterialTheme.shapes.medium, color = BrainTheme.colors.amberContainer.copy(alpha = 0.5f), modifier = Modifier.fillMaxWidth().padding(top = Space.xs)) {
                Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Warning, null, tint = BrainTheme.colors.amber)
                    Spacer(Modifier.width(Space.md))
                    Text(it, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}
