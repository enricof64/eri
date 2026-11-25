package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.data.ApiAgentSource
import io.github.enricof64.eri.chat.studio.ApiStudioSource
import io.github.enricof64.eri.chat.studio.DraftTarget
import io.github.enricof64.eri.chat.studio.SharedAccounts
import io.github.enricof64.eri.chat.studio.StudioTab
import io.github.enricof64.eri.chat.studio.StudioViewModel
import io.github.enricof64.eri.chat.ui.AgentEditor
import io.github.enricof64.eri.chat.ui.AgentEditorStudio
import io.github.enricof64.eri.chat.ui.AgentShareReport
import io.github.enricof64.eri.chat.ui.McpScreen
import io.github.enricof64.eri.chat.ui.StudioSkillsPanel
import io.github.enricof64.eri.chat.automation.ApiAutomationSource
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chat.ui.StudioActions
import io.github.enricof64.eri.chat.ui.StudioPage
import io.github.enricof64.eri.chat.ui.StudioPasteImportDialog
import io.github.enricof64.eri.chat.ui.StudioShareExportDialog
import io.github.enricof64.eri.chatui.rememberChatErrorTexts
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_delete
import io.github.enricof64.eri.chatui.resources.agents_delete_text
import io.github.enricof64.eri.chatui.resources.agents_saved
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.delete
import io.github.enricof64.eri.chatui.resources.error_not_found
import io.github.enricof64.eri.chatui.resources.panel_studio_open_web
import io.github.enricof64.eri.chatui.resources.gallery_copy_of
import io.github.enricof64.eri.chatui.resources.gallery_hidden_done
import io.github.enricof64.eri.chatui.resources.gallery_shown_done
import io.github.enricof64.eri.chatui.resources.studio_imp_done
import io.github.enricof64.eri.chatui.resources.studio_imp_json
import io.github.enricof64.eri.chatui.resources.studio_imp_name
import io.github.enricof64.eri.chatui.resources.studio_imp_shape
import io.github.enricof64.eri.chatui.resources.studio_imp_size
import io.github.enricof64.eri.chatui.resources.studio_installed
import io.github.enricof64.eri.chatui.resources.studio_v_restored
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.shared.history.AgentPublish
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

private sealed interface StudioDialogState {
    data class Edit(val existing: ChatAgent?, val draft: AgentForm? = null) : StudioDialogState
    data class Delete(val agent: ChatAgent) : StudioDialogState
    data class Export(val agent: ChatAgent, val fileName: String, val text: String) : StudioDialogState
    data object Import : StudioDialogState
}

private fun String.fmt1(arg: Any): String = replace("%1\$s", arg.toString()).replace("%1\$d", arg.toString())

/**
 * The Agent Studio on iOS (SPEC 444-448, same screens and view models as Android): the person's agents, the catalogue of
 * templates and ready agents, the editor (instructions, tools, documents, who can use it, publishing, «only chosen people»,
 * service states, «share as it is»), versions, duplicate / hide / delete, import (pasted) and export (share sheet).
 * SPEC 502 adds the «Tools» tab (the tool sources, MCP, with «Create agent» on a source), the «Skills» tab and «Belongs to» (the
 * shared accounts) in the editor; «Open Studio on the web» stays below the page.
 */
@Composable
fun StudioHost(ctx: PanelContext, repository: BrainRepository) {
    val errors = rememberChatErrorTexts()
    val errorsNow by rememberUpdatedState(errors)
    val agentsVm = remember(repository) { AgentsViewModel(ApiAgentSource(repository)) { e -> errorsNow.text(e) } }
    val studioVm = remember(repository) { StudioViewModel(ApiStudioSource(repository) { repository.sections() }) { e -> errorsNow.text(e) } }
    // SPEC 502: the tool sources (MCP) of the Studio's «Tools» tab, the same view model and API as Android
    val mcpVm = remember(repository) { McpViewModel(ApiAutomationSource(repository)) { e -> errorsNow.text(e) } }
    val profile by repository.profiles.state.collectAsState()
    val spaces = repository.spaces?.state?.collectAsState()?.value
    val activeProfile = profile.active
    // «Belongs to» of a new agent: the shared accounts of the profile, none inside a work space (Android's rule)
    val sharedAccounts = remember(activeProfile?.id, activeProfile?.scope, activeProfile?.userId, spaces) {
        activeProfile?.let { p -> SharedAccounts.of(p.scope, p.userId, spaces?.get(p.id)?.let { SpaceRules.activeWork(it) } != null) }.orEmpty()
    }
    val lang = remember { if (ctx.controller.language.lowercase().startsWith("it")) "it" else "en" }
    val ags by agentsVm.state.collectAsState()
    val sts by studioVm.state.collectAsState()

    var tab by remember { mutableStateOf(StudioTab.AGENTS) }
    var dialog by remember { mutableStateOf<StudioDialogState?>(null) }
    var shareReport by remember { mutableStateOf<AgentPublish?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(agentsVm) { agentsVm.notices.collect { notice = it } }
    LaunchedEffect(studioVm) { studioVm.notices.collect { notice = it } }
    LaunchedEffect(notice) { if (notice != null) { delay(3500); notice = null } }

    val savedText = stringResource(Res.string.agents_saved)
    val hiddenText = stringResource(Res.string.gallery_hidden_done)
    val shownText = stringResource(Res.string.gallery_shown_done)
    val copyOfText = stringResource(Res.string.gallery_copy_of)
    val installedText = stringResource(Res.string.studio_installed)
    val importedText = stringResource(Res.string.studio_imp_done)
    val restoredText = stringResource(Res.string.studio_v_restored)
    val notFoundText = stringResource(Res.string.error_not_found)
    val invalid = mapOf(
        "size" to stringResource(Res.string.studio_imp_size),
        "json" to stringResource(Res.string.studio_imp_json),
        "shape" to stringResource(Res.string.studio_imp_shape),
        "name" to stringResource(Res.string.studio_imp_name),
    )
    val uri = LocalUriHandler.current
    val web = rememberPanelLoad("web") { ctx.backend.webUrl() }

    val actions = StudioActions(
        onClose = ctx.close,
        onTab = { tab = it },
        onChat = { a ->
            agentsVm.markUsed(a)
            ctx.controller.newChat(null, a.id, a.name)
            ctx.close()
        },
        onEdit = { a, form -> dialog = StudioDialogState.Edit(a, form) },
        onOpen = { id ->
            val a = agentsVm.find(id)
            if (a != null) dialog = StudioDialogState.Edit(a) else { agentsVm.refresh(); notice = notFoundText }
        },
        onDuplicate = { a -> agentsVm.duplicate(a, copyOfText.fmt1(a.name)) { copy -> dialog = StudioDialogState.Edit(copy) } },
        onExport = { a -> studioVm.export(a) { name, text -> dialog = StudioDialogState.Export(a, name, text) } },
        onImport = { dialog = StudioDialogState.Import },
        onInstall = { presetId ->
            studioVm.install(presetId, lang) { a ->
                agentsVm.upsert(a)
                notice = installedText.fmt1(a.name)
                dialog = StudioDialogState.Edit(a)
            }
        },
        // «Create agent» on a tool source (its detail page): a draft in the editor, or the installed ready agent (as Android's ChatHome)
        onMakeAgent = { src ->
            studioVm.agentFromServer(src.id, lang, find = agentsVm::find) { target ->
                when (target) {
                    is DraftTarget.Form -> dialog = StudioDialogState.Edit(null, target.form)
                    is DraftTarget.Agent -> {
                        target.agent?.let { agentsVm.upsert(it) }
                        if (target.installed) notice = installedText.fmt1(target.agent?.name.orEmpty())
                        val a = target.agent ?: agentsVm.find(target.id)
                        if (a != null) dialog = StudioDialogState.Edit(a) else { agentsVm.refresh(); notice = notFoundText }
                    }
                }
            }
        },
        onLoad = { studioVm.loadTemplates(lang); agentsVm.refresh() },
        onNotice = { notice = it },
        onHide = { a, on -> agentsVm.setHidden(a, on) { notice = (if (on) hiddenText else shownText).fmt1(a.name) } },
        onDelete = { a -> dialog = StudioDialogState.Delete(a) },
    )

    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        Column(Modifier.fillMaxSize()) {
            StudioPage(
                tab = tab, agents = ags, studio = sts, actions = actions,
                sources = {
                    McpScreen(
                        mcpVm, onClose = actions.onClose, onNotice = actions.onNotice, embedded = true,
                        agents = ags.agents, onMakeAgent = actions.onMakeAgent, integrations = sts.integrations, lang = lang,
                    )
                },
                skills = { StudioSkillsPanel(repository, activeProfile?.id) },
                modifier = Modifier.weight(1f),
            )
            (web.state as? PanelLoad.Ok)?.value?.let { base ->
                Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                    BrainButton(stringResource(Res.string.panel_studio_open_web), onClick = { runCatching { uri.openUri(base.trimEnd('/') + "/chat.html") } },
                        filled = false, icon = Icons.Rounded.OpenInBrowser, height = 40.dp)
                }
            }
        }
        notice?.let { n ->
            Text(n, style = BrainType.meta, color = BrainTheme.colors.t1,
                modifier = Modifier.align(Alignment.BottomCenter).padding(24.dp).background(BrainTheme.colors.s2).padding(horizontal = 14.dp, vertical = 10.dp))
        }
    }

    when (val d = dialog) {
        is StudioDialogState.Edit -> AgentEditor(
            existing = d.existing,
            catalogue = ags.catalogue,
            sharedAccounts = sharedAccounts,
            saving = ags.saving,
            // a source may have been added since the last time: the tools are fetched again
            onLoadCatalogue = { agentsVm.loadCatalogue(force = true) },
            share = ags.share,
            onLoadShare = { tools, people -> agentsVm.loadSharePlan(tools, people) },
            initial = d.draft,
            studio = AgentEditorStudio(
                templates = sts.templates?.templates.orEmpty(),
                writing = sts.writing,
                busy = sts.busy,
                onLoad = { studioVm.loadTemplates(lang) },
                onWrite = { form, done -> studioVm.write(form, lang, done) },
                versions = sts.versions,
                versionsLoading = sts.versionsLoading,
                onVersions = { a -> studioVm.loadVersions(a.id) },
                onCloseVersions = studioVm::closeVersions,
                onRestore = { a, n ->
                    studioVm.restore(a.id, n) { restored ->
                        agentsVm.upsert(restored)
                        notice = restoredText.fmt1(n)
                        dialog = StudioDialogState.Edit(restored)
                    }
                },
                onExport = { a -> actions.onExport(a) },
            ),
            onDismiss = { dialog = null; studioVm.closeVersions() },
            onSave = { form ->
                agentsVm.save(d.existing, form) { saved ->
                    notice = savedText
                    saved.publish?.takeIf { it.issues().isNotEmpty() }?.let { shareReport = it }
                    dialog = null
                }
            },
            onDelete = d.existing?.let { a -> { dialog = StudioDialogState.Delete(a) } },
        )
        is StudioDialogState.Delete -> AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(Res.string.agents_delete)) },
            text = { Text(stringResource(Res.string.agents_delete_text, d.agent.name)) },
            confirmButton = { TextButton(onClick = { agentsVm.delete(d.agent); dialog = null }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { dialog = null }) { Text(stringResource(Res.string.cancel)) } },
        )
        is StudioDialogState.Export -> StudioShareExportDialog(d.agent.name, d.fileName, d.text, onDismiss = { dialog = null })
        StudioDialogState.Import -> StudioPasteImportDialog(busy = sts.busy, onDismiss = { dialog = null }) { text ->
            studioVm.import(text, onInvalid = { r -> notice = invalid[r] ?: invalid.getValue("shape") }, lang = lang) { a ->
                agentsVm.upsert(a)
                notice = importedText.fmt1(a.name)
                dialog = StudioDialogState.Edit(a)
            }
        }
        null -> Unit
    }

    shareReport?.let { AgentShareReport(it) { shareReport = null } }
}
