// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.trash.AppTrash
import io.github.enricof64.eri.archive.trash.TrashItem
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** What is in the app's trash: put back, remove for good, empty. Things older than 30 days are gone when this opens. */
@Composable
internal fun TrashScreen(trash: AppTrash, back: () -> Unit) {
    var items by remember { mutableStateOf<List<TrashItem>?>(null) }
    var refresh by remember { mutableIntStateOf(0) }
    var failed by remember { mutableStateOf(false) }
    var confirmEmpty by remember { mutableStateOf(false) }
    BackHandler(onBack = back)
    LaunchedEffect(refresh) {
        items = withContext(Dispatchers.IO) { trash.purgeExpired(); trash.list() }
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.trash_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.trash_intro), style = MaterialTheme.typography.bodyMedium)
        if (failed) Text(stringResource(R.string.trash_restore_failed), style = MaterialTheme.typography.bodyLarge)
        val list = items
        when {
            list == null -> Text(stringResource(R.string.sync_loading))
            list.isEmpty() -> Text(stringResource(R.string.trash_empty), style = MaterialTheme.typography.bodyLarge)
            else -> {
                OutlinedButton({ confirmEmpty = true }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_empty_all)) }
                LazyColumn(Modifier.fillMaxWidth().weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(list, key = { it.id }) { t ->
                        val days = trash.daysLeft(t)
                        Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                            Text(t.name, style = MaterialTheme.typography.titleMedium)
                            Text(
                                listOf(StorageRules.size(t.size), pluralStringResource(R.plurals.trash_days_left, days, days)).joinToString(" - "),
                                style = MaterialTheme.typography.bodyMedium,
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton({
                                    failed = trash.restore(t.id) == null
                                    refresh++
                                }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_restore)) }
                                OutlinedButton({
                                    trash.deleteForever(t.id)
                                    refresh++
                                }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_delete_forever)) }
                            }
                        }
                    }
                }
            }
        }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
    if (confirmEmpty) {
        AlertDialog(
            onDismissRequest = { confirmEmpty = false },
            text = { Text(stringResource(R.string.trash_empty_confirm)) },
            confirmButton = { TextButton({ trash.empty(); confirmEmpty = false; refresh++ }) { Text(stringResource(R.string.trash_empty_all)) } },
            dismissButton = { TextButton({ confirmEmpty = false }) { Text(stringResource(R.string.trash_cancel)) } },
        )
    }
}
