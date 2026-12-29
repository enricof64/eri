// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.FilingChoice
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailError
import io.github.enricof64.eri.mail.FilingController
import io.github.enricof64.eri.mail.FilingFolder
import io.github.enricof64.eri.mail.FilingRow
import io.github.enricof64.eri.mail.FilingRowStatus
import io.github.enricof64.eri.mail.FilingUi
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** «Save in ERI Files» under the attachments of a message: drawn only when the server has the feature on. One tap opens the sheet; nothing is saved by opening it. */
@Composable
internal fun FilingAction(c: MailController, mailbox: String, messageId: String) {
    val scope = rememberCoroutineScope()
    val available by produceState(false, c) { value = try { c.backend.filingAvailable() } catch (e: MailError) { false } }
    if (!available) return
    val ctl = remember(c, messageId) { FilingController(c.backend, scope) }
    val ui = ctl.state.collectAsState().value[messageId]
    TextButton(onClick = { ctl.open(mailbox, messageId) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.filing_save), color = BrainTheme.colors.t2) }
    if (ui != null) FilingSheet(ctl, messageId, ui) { ctl.close(messageId) }
}

private fun FilingFolder.label() = (listOf(space) + path).joinToString(" / ")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FilingSheet(ctl: FilingController, mid: String, ui: FilingUi, onClose: () -> Unit) {
    val colors = BrainTheme.colors
    ModalBottomSheet(onDismissRequest = onClose, containerColor = colors.s2) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = Space.margin).padding(bottom = Space.lg).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(stringResource(Res.string.filing_title), style = BrainType.cardTitle, color = colors.t1)
            Text(stringResource(Res.string.filing_intro), style = BrainType.meta, color = colors.t2)
            when (ui) {
                FilingUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.filing_loading), style = BrainType.meta, color = colors.t2)
                }
                is FilingUi.Failed -> Text(stringResource(Res.string.filing_failed, ui.code), style = BrainType.bodySmall, color = colors.rose)
                is FilingUi.Ready -> {
                    if (ui.rows.isEmpty()) Text(stringResource(Res.string.filing_none), style = BrainType.bodySmall, color = colors.t2)
                    ui.rows.forEach { FilingRowCard(ctl, mid, it, ui.tree) }
                    if (ui.skipped > 0) Text(stringResource(Res.string.filing_skipped), style = BrainType.meta, color = colors.t3)
                    if (ui.rows.count { !it.saved } > 1) Button(onClick = { ctl.saveAll(mid) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.filing_save_all)) }
                }
            }
            TextButton(onClick = onClose, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.filing_close)) }
        }
    }
}

@Composable
private fun FilingRowCard(ctl: FilingController, mid: String, row: FilingRow, tree: List<FilingFolder>?) {
    val colors = BrainTheme.colors
    val aid = row.item.attachment.id
    val busy = row.status == FilingRowStatus.Saving || row.status == FilingRowStatus.Undoing
    var picking by remember(aid) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Text(row.item.attachment.name, style = BrainType.bodySmall, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (row.saved) {
            val s = row.item.saved
            Text(
                when { s == null -> stringResource(Res.string.filing_saved_in, ""); s.toSort -> stringResource(Res.string.filing_saved_sort); else -> stringResource(Res.string.filing_saved_in, row.choice.label.ifBlank { s.space }) },
                style = BrainType.meta, color = colors.t2,
            )
            if (s?.adopted == true) Text(stringResource(Res.string.filing_saved_twin), style = BrainType.meta, color = colors.t3)
            TextButton(onClick = { ctl.undo(mid, aid) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.filing_undo), color = colors.t2) }
            return@Column
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            row.item.suggestions.forEach { s ->
                BrainChip(s.label.ifBlank { s.path.joinToString(" / ") }, selected = !row.choice.toSort && row.choice.folder == s.uid, onClick = { ctl.choose(mid, aid, FilingChoice(folder = s.uid, label = s.label)) })
            }
            BrainChip(stringResource(Res.string.filing_to_sort), selected = row.choice.toSort, onClick = { ctl.choose(mid, aid, FilingChoice(toSort = true)) })
            BrainChip(stringResource(Res.string.filing_other), selected = !row.choice.toSort && row.item.suggestions.none { it.uid == row.choice.folder }, onClick = { ctl.loadTree(mid); picking = true })
        }
        DropdownMenu(expanded = picking, onDismissRequest = { picking = false }) {
            (tree ?: emptyList()).take(200).forEach { f ->
                DropdownMenuItem(text = { Text(f.label(), maxLines = 1, overflow = TextOverflow.Ellipsis) }, onClick = { picking = false; ctl.choose(mid, aid, FilingChoice(folder = f.id, label = f.label())) })
            }
        }
        (row.status as? FilingRowStatus.Failed)?.let { Text(stringResource(Res.string.filing_row_failed, it.code), style = BrainType.meta, color = colors.rose) }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Button(onClick = { ctl.save(mid, aid) }, enabled = !busy, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.filing_save_one)) }
            if (busy) { CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.filing_saving), style = BrainType.meta, color = colors.t2) }
        }
    }
}
