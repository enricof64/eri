package io.github.enricof64.eri.chatui.more

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.TrashedConversation
import io.github.enricof64.eri.shared.history.daysLeft
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * What the platform adds to the Settings page: the account card (who is signed in, sign out, switch profile), which
 * lives in :core:onboarding and needs the app's account manager. null = no account card.
 */
class ChatSettingsHost(val account: (@Composable () -> Unit)? = null)

/** The page the list's menu opened: the archive, the trash or Settings. */
@Composable
fun ChatMorePage(page: ChatPage, controller: ChatController, host: ChatSettingsHost?, onClose: () -> Unit) {
    val more = controller.more ?: return
    when (page) {
        ChatPage.ARCHIVED -> ArchivedPage(more.library, controller, onClose)
        ChatPage.TRASH -> TrashPage(more.library, onClose)
        ChatPage.SETTINGS -> SettingsPage(more.settings, host, onClose)
    }
}

// ── archive ──────────────────────────────────────────────────────────────────

@Composable
private fun ArchivedPage(model: ChatLibraryModel, controller: ChatController, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val s by model.archived.collectAsState()
    LaunchedEffect(model) { model.loadArchived() }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.more_archived), onClose, subtitle = stringResource(Res.string.archived_sub))
        s.actionError?.let { Text(it, style = BrainType.bodySmall, color = c.rose, modifier = Modifier.padding(horizontal = 20.dp, vertical = Space.xs)) }
        when {
            s.error != null && s.items.isEmpty() -> ErrorState(
                title = stringResource(Res.string.chat_error_title), message = s.error.orEmpty(),
                actionLabel = stringResource(Res.string.chat_retry), onAction = { model.loadArchived() }, modifier = Modifier.padding(top = Space.xl),
            )
            !s.loaded -> Loading()
            s.items.isEmpty() -> Empty(stringResource(Res.string.archived_empty))
            else -> LazyColumn(Modifier.fillMaxSize()) {
                items(s.items, key = { it.id }) { cv ->
                    Row(Modifier.fillMaxWidth().clickable { controller.open(cv.id) }.padding(start = 20.dp, end = Space.xs, top = Space.md, bottom = Space.md), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Archive, null, Modifier.size(18.dp), tint = c.t3)
                        Spacer(Modifier.size(Space.md))
                        Column(Modifier.weight(1f)) {
                            Text(cv.title.ifBlank { stringResource(Res.string.chat_untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            val sub = cv.preview.ifBlank { cv.summary }
                            if (sub.isNotBlank()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
                        }
                        TextButton(onClick = { model.unarchive(cv) }) { Text(stringResource(Res.string.archived_restore), color = c.t1) }
                    }
                    Box(Modifier.fillMaxWidth().padding(horizontal = 20.dp).height(1.dp).background(c.line))
                }
            }
        }
    }
}

// ── trash ────────────────────────────────────────────────────────────────────

@Composable
private fun TrashPage(model: ChatLibraryModel, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val s by model.trash.collectAsState()
    LaunchedEffect(model) { model.loadTrash() }
    var purging by remember { mutableStateOf<TrashedConversation?>(null) }
    var emptying by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.more_trash), onClose, subtitle = stringResource(Res.string.trash_sub, s.retentionDays),
            action = if (s.items.isNotEmpty()) ({ TextButton(onClick = { emptying = true }) { Text(stringResource(Res.string.trash_empty_all), color = c.rose) } }) else null)
        s.actionError?.let { Text(it, style = BrainType.bodySmall, color = c.rose, modifier = Modifier.padding(horizontal = 20.dp, vertical = Space.xs)) }
        when {
            s.error != null && s.items.isEmpty() -> ErrorState(
                title = stringResource(Res.string.chat_error_title), message = s.error.orEmpty(),
                actionLabel = stringResource(Res.string.chat_retry), onAction = { model.loadTrash() }, modifier = Modifier.padding(top = Space.xl),
            )
            !s.loaded -> Loading()
            s.items.isEmpty() -> Empty(stringResource(Res.string.trash_empty))
            else -> {
                val now = kotlin.time.Clock.System.now().epochSeconds.toDouble()
                LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 20.dp, end = 20.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(s.items, key = { it.id }) { item ->
                        val shape = RoundedCornerShape(16.dp)
                        Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).padding(14.dp)) {
                            Text(item.title.ifBlank { stringResource(Res.string.chat_untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            daysLeft(item.purgeAfter, now)?.let { n ->
                                Text(if (n == 0) stringResource(Res.string.trash_removed_today) else pluralStringResource(Res.plurals.trash_days_left, n, n), style = BrainType.meta, color = c.t3)
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = { model.restore(item) }) { Text(stringResource(Res.string.trash_restore), color = c.t1) }
                                TextButton(onClick = { purging = item }) { Text(stringResource(Res.string.trash_purge), color = c.rose) }
                            }
                        }
                    }
                }
            }
        }
    }
    purging?.let { item ->
        Confirm(stringResource(Res.string.trash_purge), stringResource(Res.string.trash_purge_text, item.title.ifBlank { stringResource(Res.string.chat_untitled) }),
            stringResource(Res.string.trash_purge), onDismiss = { purging = null }) { model.purge(item) }
    }
    if (emptying) Confirm(stringResource(Res.string.trash_empty_all), stringResource(Res.string.trash_empty_text),
        stringResource(Res.string.trash_empty_all), onDismiss = { emptying = false }) { model.emptyTrash() }
}

@Composable
private fun Confirm(title: String, text: String, confirm: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    val c = BrainTheme.colors
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = { TextButton(onClick = { onDismiss(); onConfirm() }) { Text(confirm, color = c.rose) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.chat_cancel)) } },
    )
}

@Composable
private fun Loading() = Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 72.dp, mode = OrbMode.THINKING) }

@Composable
private fun Empty(text: String) = Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) {
    Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t3)
}

// ── settings ─────────────────────────────────────────────────────────────────

@Composable
private fun SettingsPage(model: ChatSettingsModel, host: ChatSettingsHost?, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val s by model.state.collectAsState()
    val uri = LocalUriHandler.current
    LaunchedEffect(model) { model.load() }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.settings_title), onClose, subtitle = stringResource(Res.string.settings_sub))
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(Space.md)) {
            host?.account?.invoke()
            Text(stringResource(Res.string.settings_chat), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            val prefs = s.prefs
            when {
                prefs != null && !ChatSettingsRules.storesDefaults(prefs) -> Text(stringResource(Res.string.settings_old_server), style = BrainType.bodySmall, color = c.t3)
                prefs != null -> {
                    val models = s.models
                    if (models != null) {
                        val choices = ChatSettingsRules.modelChoices(models)
                        if (choices.isNotEmpty()) ChoiceRow(
                            title = stringResource(Res.string.settings_default_model),
                            selected = prefs.defaultModel.orEmpty(),
                            options = listOf("" to stringResource(Res.string.settings_model_auto)) + choices.map { it.id to it.label.ifBlank { it.id } },
                            onSelect = { model.setDefaultModel(it.ifEmpty { null }) },
                        )
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(end = Space.md)) {
                            Text(stringResource(Res.string.settings_thinking), style = BrainType.body, color = c.t1)
                            Text(stringResource(Res.string.settings_thinking_body), style = BrainType.bodySmall, color = c.t3)
                        }
                        BrainSwitch(checked = prefs.reasoningDefault ?: false, onCheckedChange = model::setThinking)
                    }
                    val levels = if (models != null) ChatSettingsRules.levelChoices(models, prefs.defaultModel) else emptyList()
                    if (levels.isNotEmpty()) ChoiceRow(
                        title = stringResource(Res.string.settings_level),
                        selected = prefs.reasoningLevel.orEmpty(),
                        options = listOf("" to stringResource(Res.string.settings_level_default)) + levels.map { it to it.replaceFirstChar { ch -> ch.uppercase() } },
                        onSelect = { model.setLevel(it.ifEmpty { null }) },
                    )
                }
                s.error != null -> ErrorState(
                    title = stringResource(Res.string.chat_error_title), message = s.error.orEmpty(),
                    actionLabel = stringResource(Res.string.chat_retry), onAction = model::load,
                )
                else -> Text(stringResource(Res.string.settings_loading), style = BrainType.bodySmall, color = c.t3)
            }
            s.saveError?.let { msg ->
                Text(msg, style = BrainType.bodySmall, color = c.rose, modifier = Modifier.fillMaxWidth().clickable(onClick = model::dismissSaveError))
            }
            // the rest is edited on the web (the owner's rule): spending caps and model access are admin-only there
            Text(stringResource(Res.string.settings_web_body), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = Space.md))
            s.webUrl?.let { url ->
                BrainButton(stringResource(Res.string.settings_web), onClick = { runCatching { uri.openUri(url) } }, filled = false, icon = Icons.Rounded.OpenInBrowser, height = 40.dp)
            }
        }
    }
}

/** A labelled value that opens a menu of [options] (id to label); `""` is the «automatic» one. */
@Composable
private fun ChoiceRow(title: String, selected: String, options: List<Pair<String, String>>, onSelect: (String) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth()) {
        Text(title, style = BrainType.body, color = c.t1)
        Box(Modifier.padding(top = Space.xs)) {
            Row(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(14.dp))
                    .clickable { open = true }.padding(horizontal = Space.md, vertical = Space.md),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(options.firstOrNull { it.first == selected }?.second ?: options.first().second, style = BrainType.body, color = c.t1, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Icon(Icons.Rounded.ExpandMore, null, tint = c.t3)
            }
            DropdownMenu(open, { open = false }) {
                options.forEach { (id, label) ->
                    DropdownMenuItem(text = { Text(label, color = if (id == selected) c.t1 else c.t2) }, onClick = { open = false; if (id != selected) onSelect(id) })
                }
            }
        }
    }
}

// ── move to project ──────────────────────────────────────────────────────────

/** «Move to project»: the person's projects as radio rows, plus «No project». */
@Composable
fun MoveToProjectDialog(controller: ChatController, cv: HistoryConversation, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var choices by remember(cv.id) { mutableStateOf<ProjectChoices?>(null) }
    var choice by remember(cv.id) { mutableStateOf(cv.projectId) }
    LaunchedEffect(cv.id) { choices = controller.projectChoices() }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.move_to_project)) },
        text = {
            val ch = choices
            when {
                ch == null -> Text(stringResource(Res.string.settings_loading), style = BrainType.bodySmall, color = c.t3)
                ch.error != null -> Text(ch.error, style = BrainType.bodySmall, color = c.rose)
                ch.targets.isEmpty() -> Text(stringResource(Res.string.move_empty), style = BrainType.bodySmall, color = c.t3)
                else -> LazyColumn(Modifier.heightIn(max = 360.dp)) {
                    item("none") { RadioRow(stringResource(Res.string.move_no_project), choice == null) { choice = null } }
                    items(ch.targets, key = { it.id }) { p -> RadioRow(projectLabel(p), choice == p.id) { choice = p.id } }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { controller.moveToProject(cv, choice); onDismiss() }, enabled = choices?.error == null && choices?.targets?.isNotEmpty() == true && choice != cv.projectId) {
                Text(stringResource(Res.string.move_confirm))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.chat_cancel)) } },
    )
}

@Composable
private fun projectLabel(p: HistoryProject): String =
    (p.icon?.let { "$it " } ?: "") + p.name.ifBlank { p.id } + if (p.shared) " · " + stringResource(Res.string.move_shared) else ""

@Composable
private fun RadioRow(label: String, selected: Boolean, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).clickable(onClick = onClick).padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected = selected, onClick = onClick)
        Text(label, style = BrainType.body, color = BrainTheme.colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}
