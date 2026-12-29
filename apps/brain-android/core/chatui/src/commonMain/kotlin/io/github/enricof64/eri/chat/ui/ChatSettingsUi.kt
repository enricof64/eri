// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.shared.model.AssistantNames
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import io.github.enricof64.eri.shared.history.location
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.settings.ChatSettings
import io.github.enricof64.eri.chat.settings.ContentLanguage
import io.github.enricof64.eri.chat.settings.ChatSettingsViewModel
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.model.Integration
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** A page of the settings that the platform app fills in (notifications, the person's preferences, appearance, Android Auto…). */
class SettingsExtraPage(
    val id: String,
    val title: @Composable () -> String,
    val summary: @Composable () -> String = { "" },
    /** Not null = the row opens a page of the chat app instead of a sub-page of the settings (e.g. Safety). */
    val onOpen: (() -> Unit)? = null,
    val content: @Composable () -> Unit,
)

/** What the settings list shows around the shared pages: [account] first, then Chat, Links, Server functions, then [pages] in order. */
class ChatSettingsSlots(
    val account: @Composable () -> Unit,
    val pages: List<SettingsExtraPage>,
    /** Where the Usage page reads from (SPEC §1007); null = no «Usage» row (the host has no such source). */
    val usage: io.github.enricof64.eri.chat.usage.UsageSource? = null,
)

@Composable
fun ChatSettingsContent(
    vm: ChatSettingsViewModel,
    slots: ChatSettingsSlots,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val host = currentCodeHost()
    LaunchedEffect(Unit) { vm.load() }
    var sub by rememberSaveable { mutableStateOf<String?>(null) }
    val state by host.collect(vm.state)

    if (sub != null) {
        host.BackHandler(enabled = true) { sub = null }
    }

    if (sub == null) {
        SettingsRootPage(state, slots, onClose, onSubpage = { sub = it }, modifier)
    } else {
        when (sub) {
            "account" -> SettingsSubpage(title = stringResource(Res.string.settings_account), onBack = { sub = null }, modifier) { slots.account() }
            "chat" -> ChatSettingsSubpage(state, vm, onBack = { sub = null }, modifier)
            "links" -> LinksSettingsSubpage(state, onBack = { sub = null }, modifier)
            "server" -> ServerFunctionsSubpage(state, onBack = { sub = null }, modifier)
            "usage" -> slots.usage?.let { src ->
                val scope = androidx.compose.runtime.rememberCoroutineScope()
                val model = remember(src) { io.github.enricof64.eri.chat.usage.UsageModel(src, scope) { it.message ?: "" } }
                SettingsSubpage(title = stringResource(Res.string.usage_title), onBack = { sub = null }, modifier) {
                    io.github.enricof64.eri.chat.usage.UsageContent(model)
                }
            }
            else -> slots.pages.firstOrNull { it.id == sub }?.let { page ->
                SettingsSubpage(title = page.title(), onBack = { sub = null }, modifier) { page.content() }
            }
        }
    }
}

@Composable
private fun SettingsRootPage(
    state: io.github.enricof64.eri.chat.settings.ChatSettingsState,
    slots: ChatSettingsSlots,
    onClose: () -> Unit,
    onSubpage: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier.fillMaxSize().background(BrainTheme.colors.bg).verticalScroll(rememberScrollState())) {
        PageTopBar(stringResource(Res.string.settings_title), onClose)
        Column(Modifier.padding(Space.md)) {
            SettingsRow(
                title = stringResource(Res.string.settings_account),
                summary = "",
                onClick = { onSubpage("account") }
            )
            SettingsRow(
                title = stringResource(Res.string.settings_chat),
                summary = chatSummary(state.prefs),
                onClick = { onSubpage("chat") }
            )
            SettingsRow(
                title = stringResource(Res.string.settings_links),
                summary = linksSummary(state.integrations),
                onClick = { onSubpage("links") }
            )
            SettingsRow(
                title = stringResource(Res.string.settings_server_functions),
                summary = serverSummary(state.integrations),
                onClick = { onSubpage("server") }
            )
            if (slots.usage != null) {
                SettingsRow(title = stringResource(Res.string.usage_title), summary = stringResource(Res.string.usage_summary), onClick = { onSubpage("usage") })
            }
            slots.pages.forEach { page ->
                SettingsRow(title = page.title(), summary = page.summary(), onClick = { page.onOpen?.invoke() ?: onSubpage(page.id) })
            }
        }
    }
}

@Composable
private fun SettingsRow(
    title: String,
    summary: String,
    onClick: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(vertical = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            if (summary.isNotEmpty()) {
                Text(summary, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
        }
        Icon(Icons.Default.ChevronRight, null, tint = BrainTheme.colors.t2)
    }
}

@Composable
private fun SettingsSubpage(
    title: String,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Column(modifier.fillMaxSize().background(BrainTheme.colors.bg).verticalScroll(rememberScrollState())) {
        PageTopBar(title, onBack)
        Column(Modifier.padding(Space.md)) {
            content()
        }
    }
}

@Composable
private fun ChatSettingsSubpage(
    state: io.github.enricof64.eri.chat.settings.ChatSettingsState,
    vm: ChatSettingsViewModel,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    SettingsSubpage(stringResource(Res.string.settings_chat), onBack, modifier) {
        AssistantNameSection(state, vm)
        val prefs = state.prefs
        if (prefs == null) {
            if (state.prefsError != null) {
                Text(state.prefsError!!, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            } else {
                Text(stringResource(Res.string.settings_loading), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            return@SettingsSubpage
        }

        if (prefs.ironicTone != null) {
            Row(Modifier.fillMaxWidth().padding(bottom = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.settings_ironic_tone_title), style = MaterialTheme.typography.bodyMedium)
                    Text(stringResource(Res.string.settings_ironic_tone_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                BrainSwitch(checked = prefs.ironicTone ?: false, onCheckedChange = { vm.setIronic(it) })
            }
        }

        // SPEC §915: the chat board is switched on the web (settings are web-first); here it is shown, not changed
        if (prefs.board != null) {
            Column(Modifier.fillMaxWidth().padding(bottom = Space.md)) {
                Text(stringResource(Res.string.settings_board_title), style = MaterialTheme.typography.bodyMedium)
                Text(stringResource(if (prefs.board == true) Res.string.settings_board_on else Res.string.settings_board_off),
                    style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
        }

        // Language policy: what ERI writes FOR the person; seeded once from the device language
        val deviceLanguage = androidx.compose.ui.text.intl.Locale.current.language
        androidx.compose.runtime.LaunchedEffect(prefs.contentLanguage) { if (prefs.contentLanguage == null) vm.seedContentLanguage(deviceLanguage) }
        DropdownSettingRow(
            title = stringResource(Res.string.settings_content_language_title, assistantLabel()),
            selected = prefs.contentLanguage ?: ContentLanguage.of(deviceLanguage),
            options = listOf(
                "it" to stringResource(Res.string.settings_content_language_it),
                "en" to stringResource(Res.string.settings_content_language_en),
                "fr" to stringResource(Res.string.settings_content_language_fr),
            ),
            onSelected = { vm.setContentLanguage(it) },
            modifier = Modifier.padding(bottom = Space.xs)
        )
        Text(
            stringResource(Res.string.settings_content_language_body, assistantLabel()),
            style = MaterialTheme.typography.bodySmall,
            color = BrainTheme.colors.t2,
            modifier = Modifier.padding(bottom = Space.md)
        )

        Row(Modifier.fillMaxWidth().padding(bottom = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.settings_show_thinking_title), style = MaterialTheme.typography.bodyMedium)
                Text(stringResource(Res.string.settings_show_thinking_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            BrainSwitch(checked = prefs.showThinking, onCheckedChange = { vm.setShowThinking(it) })
        }

        if (prefs.reasoningDefault != null) {
            Row(Modifier.fillMaxWidth().padding(bottom = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.settings_reasoning_default_title), style = MaterialTheme.typography.bodyMedium)
                    Text(stringResource(Res.string.settings_reasoning_default_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                BrainSwitch(checked = prefs.reasoningDefault ?: false, onCheckedChange = { vm.setReasoningDefault(it) })
            }

            val levels = ChatSettings.levelChoices(state.models ?: CodeModelList(), prefs.defaultModel)
            if (levels.isNotEmpty()) {
                DropdownSettingRow(
                    title = stringResource(Res.string.settings_reasoning_level_title),
                    selected = prefs.reasoningLevel ?: "",
                    options = listOf("" to stringResource(Res.string.settings_reasoning_level_default)) + levels.map { it to levelName(it) },
                    onSelected = { vm.setReasoningLevel(it.takeIf { it.isNotEmpty() }) },
                    modifier = Modifier.padding(bottom = Space.md)
                )
            }
        }

        val models = state.models
        if (models != null && prefs.reasoningDefault != null) {     // an older server does not store it
            val choices = ChatSettings.modelChoices(models)
            if (choices.isNotEmpty()) {
                DropdownSettingRow(
                    title = stringResource(Res.string.settings_default_model_title),
                    selected = prefs.defaultModel ?: "",
                    options = listOf("" to stringResource(Res.string.settings_default_model_auto)) + choices.map { it.id to (it.label.ifBlank { it.id }) },
                    tags = choices.associate { it.id to it.location() },
                    onSelected = { vm.setDefaultModel(it.takeIf { it.isNotEmpty() }) },
                    modifier = Modifier.padding(bottom = Space.md)
                )
            }
        }

        if (models != null && prefs.reasoningDefault != null) ModelPinsSection(models, prefs.pinnedModels, vm::setPinnedModels, Modifier.padding(bottom = Space.md))

        Text(
            stringResource(Res.string.settings_chat_footer),
            style = MaterialTheme.typography.bodySmall,
            color = BrainTheme.colors.t2,
            modifier = Modifier.padding(top = Space.md)
        )

        if (state.prefsError != null) {
            Text(state.prefsError!!, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

/**
 * «Assistant name»: what the person calls their assistant (`/v1/me`, `PUT /v1/me/assistant-name`). Shown only when the server
 * speaks this contract; ERI stays the name of the app, this is only the voice that answers.
 */
@Composable
private fun AssistantNameSection(state: io.github.enricof64.eri.chat.settings.ChatSettingsState, vm: ChatSettingsViewModel) {
    val info = state.assistantName ?: return
    AssistantNameField(info, state.assistantNameError, state.assistantNameSaving, onSave = vm::setAssistantName, onReset = { vm.setAssistantName(null) }, onEdit = vm::dismissAssistantNameError)
}

/** The field itself, stateless: Android's Settings and iOS's (ERI Chat) both draw it. [onEdit] = the person typed (clears a shown error). */
@Composable
fun AssistantNameField(
    info: io.github.enricof64.eri.shared.model.AssistantNameInfo,
    err: io.github.enricof64.eri.chat.settings.AssistantNameError?,
    busy: Boolean,
    onSave: (String) -> Unit,
    onReset: () -> Unit,
    onEdit: () -> Unit,
) {
    var draft by remember(info.name) { mutableStateOf(info.name) }
    Column(Modifier.fillMaxWidth().padding(bottom = Space.md)) {
        Text(stringResource(Res.string.settings_assistant_name_title), style = MaterialTheme.typography.bodyMedium)
        androidx.compose.material3.OutlinedTextField(
            value = draft, onValueChange = { draft = it.take(AssistantNames.MAX_LEN + 8); if (err != null) onEdit() },
            singleLine = true, enabled = !busy, isError = err != null, modifier = Modifier.fillMaxWidth().padding(top = Space.xs),
            supportingText = {
                Text(
                    err?.let { assistantNameErrorText(it) } ?: stringResource(Res.string.settings_assistant_name_body),
                    color = if (err != null) MaterialTheme.colorScheme.error else BrainTheme.colors.t2,
                )
            },
        )
        Row(Modifier.padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            androidx.compose.material3.TextButton(onClick = { onSave(draft) }, enabled = !busy && draft.trim() != info.name) {
                Text(stringResource(Res.string.settings_assistant_name_save))
            }
            if (info.isOwn) androidx.compose.material3.TextButton(onClick = onReset, enabled = !busy) {
                Text(stringResource(Res.string.settings_assistant_name_reset))
            }
        }
    }
}

@Composable
private fun assistantNameErrorText(e: io.github.enricof64.eri.chat.settings.AssistantNameError): String = when {
    e.problem == AssistantNames.Problem.TOO_LONG -> stringResource(Res.string.settings_assistant_name_too_long, AssistantNames.MAX_LEN)
    e.problem == AssistantNames.Problem.NO_LETTER || e.problem == AssistantNames.Problem.EMPTY -> stringResource(Res.string.settings_assistant_name_no_letter)
    e.problem == AssistantNames.Problem.BAD_CHAR -> stringResource(Res.string.settings_assistant_name_bad_char)
    e.serverCode != null -> stringResource(Res.string.settings_assistant_name_refused)
    else -> e.message ?: stringResource(Res.string.settings_assistant_name_refused)
}

@Composable
private fun DropdownSettingRow(
    title: String,
    selected: String?,
    options: List<Pair<String, String>>,
    onSelected: (String) -> Unit,
    modifier: Modifier = Modifier,
    /** Where each option's model runs (SPEC §197): a coloured tag right of its name; none for an option without one. */
    tags: Map<String, io.github.enricof64.eri.shared.history.ModelLocation> = emptyMap(),
) {
    var expanded by remember { mutableStateOf(false) }
    Column(modifier.fillMaxWidth()) {
        Text(title, style = MaterialTheme.typography.bodyMedium)
        Row(
            Modifier
                .fillMaxWidth()
                .padding(top = Space.xs)
                .clickable { expanded = !expanded }
                .padding(Space.sm)
                .border(1.dp, BrainTheme.colors.line, MaterialTheme.shapes.small)
                .padding(Space.sm),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                options.firstOrNull { it.first == selected }?.second ?: options.firstOrNull()?.second ?: "",
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.weight(1f, fill = false)
            )
            tags[selected ?: ""]?.let { loc -> Spacer(Modifier.width(Space.sm)); ModelTag(loc) }
            Spacer(Modifier.weight(1f))
            Icon(Icons.Default.ChevronRight, null, tint = BrainTheme.colors.t2)
        }
        if (expanded) {
            Column(
                Modifier
                    .fillMaxWidth()
                    .padding(top = Space.xs)
                    .background(BrainTheme.colors.s2, MaterialTheme.shapes.small)
                    .border(1.dp, BrainTheme.colors.line, MaterialTheme.shapes.small)
            ) {
                options.forEach { (id, label) ->
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clickable {
                                onSelected(id)
                                expanded = false
                            }
                            .padding(Space.sm),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            label,
                            style = MaterialTheme.typography.bodySmall,
                            color = if (id == selected) BrainTheme.colors.aqua else BrainTheme.colors.t1,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        tags[id]?.let { loc -> Spacer(Modifier.width(Space.sm)); ModelTag(loc) }
                    }
                }
            }
        }
    }
}

@Composable
private fun LinksSettingsSubpage(
    state: io.github.enricof64.eri.chat.settings.ChatSettingsState,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val integrations = state.integrations?.items ?: emptyList()
    val links = ChatSettings.links(integrations)
    SettingsSubpage(stringResource(Res.string.settings_links), onBack, modifier) {
        if (links.isEmpty()) {
            Text(stringResource(Res.string.settings_no_links), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        } else {
            links.forEach { item ->
                IntegrationRow(item, state.integrations?.webBase)
            }
        }
        state.integrationsError?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
        state.integrations?.errors?.forEach { err ->
            Text(err, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = Space.sm))
        }
    }
}

@Composable
private fun ServerFunctionsSubpage(
    state: io.github.enricof64.eri.chat.settings.ChatSettingsState,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val integrations = state.integrations?.items ?: emptyList()
    val functions = ChatSettings.serverFunctions(integrations)
    SettingsSubpage(stringResource(Res.string.settings_server_functions), onBack, modifier) {
        if (functions.isEmpty()) {
            Text(stringResource(Res.string.settings_no_server_functions), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        } else {
            functions.forEach { item ->
                IntegrationRow(item, state.integrations?.webBase)
            }
        }
        state.integrationsError?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
        state.integrations?.errors?.forEach { err ->
            Text(err, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = Space.sm))
        }
    }
}

@Composable
private fun IntegrationRow(
    item: Integration,
    webBase: String?,
) {
    val host = currentCodeHost()
    Row(
        Modifier
            .fillMaxWidth()
            .padding(vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(item.name, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                val tone = when (item.state) {
                    io.github.enricof64.eri.shared.model.IntegrationState.CONNECTED,
                    io.github.enricof64.eri.shared.model.IntegrationState.PROVIDED_BY_SERVER -> BrainTheme.colors.aqua
                    io.github.enricof64.eri.shared.model.IntegrationState.NEEDS_ACTION -> BrainTheme.colors.rose
                    else -> BrainTheme.colors.t3
                }
                Text(stringResource(ChatSettings.stateRes(item.state)), style = MaterialTheme.typography.labelSmall, color = tone)
            }
            val reasonText = item.code.let { ChatSettings.reasonRes(it)?.let { res -> stringResource(res) } ?: item.message }
            if (reasonText.isNotEmpty()) {
                Text(reasonText, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            ChatSettings.updatedEpoch(item)?.let { at ->
                Text(stringResource(Res.string.integration_updated, io.github.enricof64.eri.chatui.relativeTimeSpan(at)),
                    style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t3)
            }
            item.note?.takeIf { it.isNotBlank() }?.let { note ->
                Text(note, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t3)
            }
            // read-only: «Reconnect» only opens the web page that does it (the sign-in flows stay on the web)
            val fixLink = if (item.canReconnect) WebLinks.of(webBase, item.webPath) else null
            if (fixLink != null) {
                Text(stringResource(Res.string.integration_reconnect_web), style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.aqua, modifier = Modifier.padding(top = Space.xs).clickable { host.openHttps(fixLink) })
            }
            val placeRes = ChatSettings.placeRes(item.route)
            if (placeRes != null) {
                val place = stringResource(placeRes)
                val link = WebLinks.of(webBase, item.webPath)
                if (link != null) {
                    Text(
                        stringResource(Res.string.settings_configured_in, place),
                        style = MaterialTheme.typography.bodySmall,
                        color = BrainTheme.colors.aqua,
                        modifier = Modifier
                            .padding(top = Space.xs)
                            .clickable { host.openHttps(link) }
                    )
                } else {
                    Text(
                        stringResource(Res.string.settings_configured_in, place),
                        style = MaterialTheme.typography.bodySmall,
                        color = BrainTheme.colors.t2,
                        modifier = Modifier.padding(top = Space.xs)
                    )
                }
            }
        }
    }
}

@Composable
private fun chatSummary(prefs: ChatPrefs?): String {
    if (prefs == null) return ""
    val parts = mutableListOf<String>()
    if (prefs.ironicTone == true) parts += stringResource(Res.string.settings_ironic_tone_title)
    if (prefs.showThinking) parts += stringResource(Res.string.settings_show_thinking_short)
    return parts.joinToString(" · ")
}

@Composable
private fun linksSummary(integrations: io.github.enricof64.eri.shared.model.Integrations?): String {
    if (integrations == null) return ""
    val items = integrations.items.filter { it.kind == "personal" || it.kind == "space" }
    val connected = items.count { it.state == io.github.enricof64.eri.shared.model.IntegrationState.CONNECTED }
    val needsAction = items.count { it.state == io.github.enricof64.eri.shared.model.IntegrationState.NEEDS_ACTION }
    val parts = mutableListOf<String>()
    if (connected > 0) parts += "$connected ${stringResource(Res.string.settings_summary_connected)}"
    if (needsAction > 0) parts += "$needsAction ${stringResource(Res.string.settings_summary_needs_action)}"
    return parts.joinToString(" · ")
}

@Composable
private fun serverSummary(integrations: io.github.enricof64.eri.shared.model.Integrations?): String {
    if (integrations == null) return ""
    val items = integrations.items.filter { it.kind == "addon" }
    val active = items.count { it.state != io.github.enricof64.eri.shared.model.IntegrationState.OFF && it.state != io.github.enricof64.eri.shared.model.IntegrationState.UNAVAILABLE }
    return "$active ${stringResource(Res.string.settings_summary_active)}"
}

