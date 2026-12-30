// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_cancel
import io.github.enricof64.eri.filesui.resources.docscan_name
import io.github.enricof64.eri.filesui.resources.docscan_q_high
import io.github.enricof64.eri.filesui.resources.docscan_q_small
import io.github.enricof64.eri.filesui.resources.docscan_q_standard
import io.github.enricof64.eri.filesui.resources.docscan_quality
import io.github.enricof64.eri.filesui.resources.docscan_save
import io.github.enricof64.eri.filesui.resources.docscan_saving
import org.jetbrains.compose.resources.stringResource

/** The last step of a scan: name the PDF and pick its size. Shared by the iOS scanner; the words are the ones of the Android flow. */
@Composable
fun ScanNameDialog(defaultName: String, saving: Boolean, onCancel: () -> Unit, onSave: (String, ScanQuality) -> Unit) {
    var name by rememberSaveable { mutableStateOf(defaultName) }
    var q by rememberSaveable { mutableStateOf(ScanQuality.STANDARD) }
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(stringResource(Res.string.docscan_save)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (saving) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CircularProgressIndicator(Modifier.wrapContentWidth()); Text(stringResource(Res.string.docscan_saving))
                    }
                } else {
                    OutlinedTextField(name, { name = it }, label = { Text(stringResource(Res.string.docscan_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text(stringResource(Res.string.docscan_quality), style = MaterialTheme.typography.labelLarge)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for ((v, label) in listOf(ScanQuality.HIGH to Res.string.docscan_q_high, ScanQuality.STANDARD to Res.string.docscan_q_standard, ScanQuality.SMALL to Res.string.docscan_q_small))
                            FilterChip(q == v, { q = v }, { Text(stringResource(label)) })
                    }
                }
            }
        },
        confirmButton = { TextButton({ onSave(name, q) }, enabled = !saving) { Text(stringResource(Res.string.docscan_save)) } },
        dismissButton = { TextButton(onCancel, enabled = !saving) { Text(stringResource(Res.string.docscan_cancel)) } },
    )
}
