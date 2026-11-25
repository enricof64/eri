package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import io.github.enricof64.eri.core.onboarding.generated.resources.work_project_tab_maps
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.TabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.projects.WorkProjectModel
import io.github.enricof64.eri.chat.projects.WorkTab
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

data class WorkProjectActions(
    val onBack: () -> Unit,
    val onNewChat: () -> Unit,
    val onOpenInWork: (HistoryProject) -> Unit,
)

/**
 * The page of an ERI Work project in ERI Chat: Chat, Mappe (read-only code maps with
 * «Genera / Aggiorna», SPEC §185) and Settings. Code, Architecture, Tickets and Folders
 * live in ERI Work (ERI Brain app and dashboard).
 */
@Composable
fun WorkProjectPage(
    p: HistoryProject,
    actions: WorkProjectActions,
    modifier: Modifier = Modifier,
    chats: LazyListScope.() -> Unit,
) {
    val c = BrainTheme.colors
    var tab by rememberSaveable(p.id) { mutableStateOf(WorkTab.CHAT) }
    val tabs = WorkProjectModel.tabsFor(p)

    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(p.name, actions.onBack, subtitle = stringResource(Res.string.work_project_managed))

        TabRow(
            selectedTabIndex = tabs.indexOf(tab).coerceAtLeast(0),
            containerColor = c.bg,
            contentColor = c.t1,
            divider = {},
        ) {
            tabs.forEach { t ->
                val label = when (t) {
                    WorkTab.CHAT -> stringResource(Res.string.work_project_tab_chat)
                    WorkTab.MAPS -> org.jetbrains.compose.resources.stringResource(CoreRes.string.work_project_tab_maps)
                    WorkTab.SETTINGS -> stringResource(Res.string.work_project_tab_settings)
                }
                Tab(selected = t == tab, onClick = { tab = t },
                    text = { Text(label, style = BrainType.label) })
            }
        }

        val ref = WorkProjectModel.workRef(p)
        if (tab == WorkTab.MAPS && ref != null) {
            CodeMapsPane(ref.first, ref.second)
            return@Column
        }
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            when (tab) {
                WorkTab.CHAT -> {
                    item("new") {
                        BrainButton(stringResource(Res.string.work_project_new_chat), onClick = actions.onNewChat,
                            icon = Icons.Rounded.Add, height = 40.dp)
                    }
                    chats()
                }
                WorkTab.SETTINGS, WorkTab.MAPS -> settingsItems(p, actions)
            }
        }
    }
}

private fun LazyListScope.settingsItems(p: HistoryProject, actions: WorkProjectActions) {
    item("name-section") {
        WpSection(stringResource(Res.string.work_project_settings_name))
    }
    item("name") {
        Text(p.name, style = BrainType.bodySmall, color = BrainTheme.colors.t1)
    }

    item("color-section") {
        WpSection(stringResource(Res.string.work_project_color))
    }
    item("color-display") {
        val colorHex = p.color
        val color = if (!colorHex.isNullOrBlank()) {
            runCatching { Color(android.graphics.Color.parseColor(colorHex)) }.getOrNull()
        } else {
            null
        }

        Row(
            Modifier.fillMaxWidth().padding(vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (color != null) {
                Box(
                    Modifier
                        .size(24.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(color),
                )
            }
            Text(
                color?.let { colorHex } ?: stringResource(Res.string.work_project_color_none),
                style = BrainType.bodySmall,
                color = BrainTheme.colors.t1,
            )
        }
    }

    item("read-only-note") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
            modifier = Modifier.padding(top = 8.dp)) {
            Icon(Icons.Rounded.Lock, null, Modifier.size(14.dp), tint = BrainTheme.colors.t3)
            Muted(stringResource(Res.string.work_project_settings_read_only))
        }
    }

    item("open-button") {
        BrainButton(
            stringResource(Res.string.work_project_open_in_work),
            onClick = { actions.onOpenInWork(p) },
            icon = Icons.AutoMirrored.Rounded.OpenInNew,
            height = 40.dp,
        )
    }
}

@Composable
private fun WpSection(text: String) = Overline(text, Modifier.padding(top = 10.dp, bottom = 2.dp))

@Composable
private fun Muted(text: String) = Text(text, style = BrainType.meta, color = BrainTheme.colors.t3)
