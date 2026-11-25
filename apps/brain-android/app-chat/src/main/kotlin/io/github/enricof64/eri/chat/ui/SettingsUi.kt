package io.github.enricof64.eri.chat.ui

import android.content.Context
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import io.github.enricof64.eri.core.onboarding.generated.resources.pp_account_title
import io.github.enricof64.eri.core.onboarding.generated.resources.pp_proactive_title
import io.github.enricof64.eri.chat.settings.ChatSettings
import io.github.enricof64.eri.chat.settings.ChatSettingsViewModel
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.model.Integration
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class SettingsSlots(
    val account: @Composable () -> Unit,
    val notifications: @Composable () -> Unit,
    val location: @Composable () -> Unit,
    val appearance: @Composable () -> Unit,
)

@Composable
fun ChatSettingsPage(
    vm: ChatSettingsViewModel,
    slots: SettingsSlots,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
) {
    LaunchedEffect(Unit) { vm.load() }
    var sub by rememberSaveable { mutableStateOf<String?>(null) }
    val state by vm.state.collectAsStateWithLifecycle()

    if (sub != null) {
        androidx.activity.compose.BackHandler(enabled = true) { sub = null }
    }

    if (sub == null) {
        SettingsRootPage(state, onClose, onSubpage = { sub = it }, modifier)
    } else {
        when (sub) {
            "account" -> SettingsSubpage(title = stringResource(Res.string.settings_account), onBack = { sub = null }, modifier) { slots.account() }
            "chat" -> ChatSettingsSubpage(state, vm, onBack = { sub = null }, modifier)
            "links" -> LinksSettingsSubpage(state, onBack = { sub = null }, modifier)
            "server" -> ServerFunctionsSubpage(state, onBack = { sub = null }, modifier)
            "notify" -> SettingsSubpage(title = stringResource(Res.string.settings_notifications), onBack = { sub = null }, modifier) {
                slots.notifications()
                // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
                val app = LocalContext.current.chatContainer
                io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(app.profiles, app.http, Modifier.padding(vertical = Space.sm))
                slots.location()
            }
            "proactive" -> SettingsSubpage(title = org.jetbrains.compose.resources.stringResource(CoreRes.string.pp_proactive_title), onBack = { sub = null }, modifier) {
                val app = LocalContext.current.chatContainer
                io.github.enricof64.eri.ui.prefs.ProactivePrefsCard(app.profiles, app.http)
            }
            "account_pages" -> SettingsSubpage(title = org.jetbrains.compose.resources.stringResource(CoreRes.string.pp_account_title), onBack = { sub = null }, modifier) {
                val app = LocalContext.current.chatContainer
                io.github.enricof64.eri.ui.prefs.AccountPagesCard(app.profiles, app.http)
            }
            "appearance" -> SettingsSubpage(title = stringResource(Res.string.settings_appearance), onBack = { sub = null }, modifier) { slots.appearance() }
            "car" -> SettingsSubpage(title = stringResource(R.string.car_setup_title), onBack = { sub = null }, modifier) { CarSetupSection() }
        }
    }
}

@Composable
private fun SettingsRootPage(
    state: io.github.enricof64.eri.chat.settings.ChatSettingsState,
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
            SettingsRow(
                title = stringResource(Res.string.settings_notifications),
                summary = "",
                onClick = { onSubpage("notify") }
            )
            SettingsRow(
                title = org.jetbrains.compose.resources.stringResource(CoreRes.string.pp_proactive_title),
                summary = "",
                onClick = { onSubpage("proactive") }
            )
            SettingsRow(
                title = org.jetbrains.compose.resources.stringResource(CoreRes.string.pp_account_title),
                summary = "",
                onClick = { onSubpage("account_pages") }
            )
            SettingsRow(
                title = stringResource(Res.string.settings_appearance),
                summary = "",
                onClick = { onSubpage("appearance") }
            )
            // SPEC §172: the permissions of ERI in Android Auto, granted once here
            val context = LocalContext.current
            val missing = remember { CarSetup.missing(context).size + if (CarSetup.micGranted(context)) 0 else 1 }
            SettingsRow(
                title = stringResource(R.string.car_setup_title),
                summary = if (missing == 0) stringResource(Res.string.car_setup_summary_ok) else stringResource(Res.string.car_setup_summary_missing, missing),
                onClick = { onSubpage("car") }
            )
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
                    options = listOf("" to stringResource(Res.string.settings_reasoning_level_default)) + levels.map { it to it },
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
    val context = LocalContext.current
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
            val reasonText = item.reason.let { ChatSettings.reasonRes(it)?.let { res -> stringResource(res) } ?: item.message }
            if (reasonText.isNotEmpty()) {
                Text(reasonText, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            item.note?.takeIf { it.isNotBlank() }?.let { note ->
                Text(note, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t3)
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
                            .clickable { context.openHttps(link) }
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

