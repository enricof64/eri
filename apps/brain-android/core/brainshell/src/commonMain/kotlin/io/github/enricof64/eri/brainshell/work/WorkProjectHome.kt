// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.work_section_home
import io.github.enricof64.eri.brainshell.resources.work_sections
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource

/** The project home's big tappable cards: one per section the project offers, two per row, a one-line figure under the name. */
@Composable
fun ProjectSectionGrid(sections: List<ProjectTab>, figure: (ProjectTab) -> String?, onOpen: (ProjectTab) -> Unit) {
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(Gap.cardGap)) {
        sections.chunked(2).forEach { row ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Gap.cardGap)) {
                row.forEach { t ->
                    BrainCard(Modifier.weight(1f).heightIn(min = 72.dp), onClick = { onOpen(t) }) {
                        Text(projectTabLabel(t), style = BrainType.cardTitle, color = c.t1)
                        figure(t)?.let { Text(it, style = BrainType.meta, color = c.t3) }
                    }
                }
                if (row.size == 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

/**
 * The always-visible strip inside a section: back to the project home, and the current section's name, which opens a sheet with
 * every section (one tap to switch). It is NOT scrollable: there is no scroll position to lose.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProjectSectionBar(current: ProjectTab, sections: List<ProjectTab>, onHome: () -> Unit, onPick: (ProjectTab) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(horizontal = Gap.margin).heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(Modifier.clickable(onClick = onHome).heightIn(min = 48.dp).padding(end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_section_home), tint = c.t2, modifier = Modifier.size(20.dp))
            Spacer(Modifier.size(6.dp))
            Text(stringResource(Res.string.work_section_home), style = BrainType.bodySmall, color = c.t2)
        }
        Spacer(Modifier.weight(1f))
        Row(Modifier.clickable { open = true }.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(projectTabLabel(current), style = BrainType.cardTitle, color = c.t1)
            Icon(Icons.Rounded.ExpandMore, contentDescription = stringResource(Res.string.work_sections), tint = c.t2, modifier = Modifier.size(20.dp))
        }
    }
    if (open) ModalBottomSheet(onDismissRequest = { open = false }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = c.bg) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp).navigationBarsPadding()) {
            Text(stringResource(Res.string.work_sections), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(bottom = 8.dp))
            sections.forEach { t ->
                Text(
                    projectTabLabel(t), style = BrainType.body, color = if (t == current) c.t1 else c.t2,
                    modifier = Modifier.fillMaxWidth().clickable { open = false; onPick(t) }.heightIn(min = 48.dp).padding(vertical = 12.dp),
                )
            }
        }
    }
}
