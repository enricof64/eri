// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.more

import io.github.enricof64.eri.ui.theme.Radii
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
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
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * What the platform adds to the Settings page: the account card (who is signed in, sign out, switch profile), which
 * lives in :core:onboarding and needs the app's account manager. null = no account card.
 */
class ChatSettingsHost(val account: (@Composable () -> Unit)? = null)

/** The page the list's menu opened: the archive, the trash or Settings. */
@Composable
fun ChatMorePage(page: ChatPage, controller: ChatHost, host: ChatSettingsHost?, onClose: () -> Unit) {
    val more = controller.more ?: return
    when (page) {
        ChatPage.ARCHIVED -> ArchivedPage(more.library, controller, onClose)
        ChatPage.TRASH -> TrashPage(more.library, onClose)
        ChatPage.SETTINGS -> SettingsPage(more.settings, host, onClose)
    }
}

// ── archive ──────────────────────────────────────────────────────────────────

@Composable
private fun ArchivedPage(model: ChatLibraryModel, controller: ChatHost, onClose: () -> Unit) {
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

/** The shared «Cestino» page (SPEC 614) over the library model. */
@Composable
private fun TrashPage(model: ChatLibraryModel, onClose: () -> Unit) {
    val s by model.trash.collectAsState()
    io.github.enricof64.eri.chat.ui.TrashPage(
        state = io.github.enricof64.eri.chat.history.TrashState(loading = !s.loaded, loaded = s.loaded, items = s.items, retentionDays = s.retentionDays),
        actions = io.github.enricof64.eri.chat.ui.TrashActions(onClose = onClose, onLoad = { model.loadTrash() }, onRestore = model::restore,
            onPurge = model::purge, onEmpty = model::emptyTrash),
        error = s.error, actionError = s.actionError, onRetry = { model.loadTrash() }, removedToday = true,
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
            // the person's own name for the assistant (the same field as Android's Settings); absent on an older server
            s.assistantName?.let { info ->
                io.github.enricof64.eri.chat.ui.AssistantNameField(
                    info, s.assistantNameError, s.assistantNameSaving,
                    onSave = model::setAssistantName, onReset = { model.setAssistantName(null) }, onEdit = model::dismissAssistantNameError,
                )
            }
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
                    if (models != null) io.github.enricof64.eri.chat.ui.ModelPinsSection(models, prefs.pinnedModels, model::setPinnedModels)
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
            // SPEC §1007: what the assistant used (a server without the page shows one calm line)
            UsageSection(model.backend)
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
                Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.row)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(Radii.row))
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

/** «Move to project» (SPEC 614: Android's [MoveDialog], with the list read when it opens). */
@Composable
fun MoveToProjectDialog(controller: ChatHost, cv: HistoryConversation, onDismiss: () -> Unit) {
    var choices by remember(cv.id) { mutableStateOf<ProjectChoices?>(null) }
    LaunchedEffect(cv.id) { choices = controller.projectChoices() }
    val ch = choices
    val loading = stringResource(Res.string.settings_loading)
    val empty = stringResource(Res.string.move_empty)
    io.github.enricof64.eri.chat.ui.MoveDialog(
        projects = ch?.targets.orEmpty(), currentProjectId = cv.projectId, onDismiss = onDismiss,
        canTakeOut = cv.projectId != null || cv.origin != null,
        spaceName = { sid -> controller.spaces?.workSpaces?.value?.firstOrNull { it.id == sid }?.name },
        onMove = { pid -> controller.moveFlow.request(cv, ch?.targets.orEmpty().firstOrNull { it.id == pid }) },
        status = when { ch == null -> loading; ch.error != null -> ch.error; ch.targets.isEmpty() -> empty; else -> null },
        statusIsError = ch?.error != null, requireChange = true,
    )
}

/** «Usage» at the end of the iOS settings page: the same content as Android's sub-page, drawn under a title. */
@Composable
private fun UsageSection(backend: io.github.enricof64.eri.chatui.ChatBackend) {
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val usage = androidx.compose.runtime.remember(backend) {
        io.github.enricof64.eri.chat.usage.UsageModel(io.github.enricof64.eri.chat.usage.UsageSource { d, g, sc -> backend.usage(d, g, sc) }, scope) { it.message ?: "" }
    }
    Text(stringResource(Res.string.usage_title), style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.md))
    io.github.enricof64.eri.chat.usage.UsageContent(usage)
}
