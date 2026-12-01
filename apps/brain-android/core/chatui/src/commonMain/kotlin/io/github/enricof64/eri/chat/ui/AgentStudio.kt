// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.agents.GalleryAction
import io.github.enricof64.eri.chat.studio.DraftTarget
import io.github.enricof64.eri.chat.studio.StudioTab
import io.github.enricof64.eri.chat.studio.StudioViewModel
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_delete
import io.github.enricof64.eri.chatui.resources.agents_delete_text
import io.github.enricof64.eri.chatui.resources.agents_saved
import io.github.enricof64.eri.chatui.resources.delete
import io.github.enricof64.eri.chatui.resources.error_not_found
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
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.history.AgentPublish
import io.github.enricof64.eri.shared.history.ChatAgent
import org.jetbrains.compose.resources.stringResource

/**
 * The parts of the Agent Studio that only the platform can draw (SPEC 635): the skills panel, the export of an agent as a
 * file and the import of one. Android: `StudioFilesUi` (file pickers); iOS: the share sheet and a pasted text
 * ([StudioShareExportDialog], [StudioPasteImportDialog]).
 */
interface StudioPlatform {
    @Composable fun StudioSkills()
    @Composable fun StudioExportDialog(agentName: String, fileName: String, text: String, onDismiss: () -> Unit)
    @Composable fun StudioImportDialog(busy: Boolean, onDismiss: () -> Unit, onImport: (String) -> Unit)
}

/** What the chat around the Studio does when it makes something happen (Android: the open chat; iOS: the panel). */
class AgentStudioHooks(
    /** «New chat» with this agent. */
    val onChat: (ChatAgent) -> Unit,
    /** An agent was saved ([existing] null = it is new). */
    val onSaved: (existing: ChatAgent?, saved: ChatAgent) -> Unit = { _, _ -> },
    /** An agent was deleted. */
    val onDeleted: (ChatAgent) -> Unit = {},
)

private sealed interface AgentDialog {
    /** The builder: an agent, or a new one ([draft] = pre-filled from a template or a tool source). */
    data class Edit(val existing: ChatAgent?, val draft: AgentForm? = null) : AgentDialog
    data class Delete(val agent: ChatAgent) : AgentDialog
}

/** The Agent Studio's own dialogs, over the builder too (export, import). */
private sealed interface StudioFileDialog {
    data class Export(val agent: ChatAgent, val fileName: String, val text: String) : StudioFileDialog
    data object Import : StudioFileDialog
}

internal class AgentStudioTexts(
    val saved: String,
    val hidden: String,
    val shown: String,
    val copyOf: String,
    val installed: String,
    val imported: String,
    val restored: String,
    val notFound: String,
    val invalid: Map<String, String>,
)

/**
 * The orchestration of agents and the Studio (SPEC 635): which dialog is open (the builder, delete, export, import,
 * the publishing report), what a tap in the gallery or in the Studio does, and the dialogs themselves. It was 300 lines
 * inside Android's `ChatHome` and a copy of them in iOS' `StudioHost`; both now build one of these.
 *
 * It does not collect `agents.notices` / `studio.notices`: the screen around it already shows them (one collector, one toast).
 */
@Stable
class AgentStudio internal constructor(
    private val agents: AgentsViewModel,
    private val studio: StudioViewModel?,
    private val lang: String,
    private var toast: (String) -> Unit,
    private var texts: AgentStudioTexts,
    private var hooks: AgentStudioHooks,
    private var sharedAccounts: List<String>,
) {
    /** The screen's latest lambdas and texts (the host outlives a recomposition). */
    internal fun update(toast: (String) -> Unit, texts: AgentStudioTexts, hooks: AgentStudioHooks, sharedAccounts: List<String>) {
        this.toast = toast; this.texts = texts; this.hooks = hooks; this.sharedAccounts = sharedAccounts
    }

    /** The Studio's open tab (the drawer, the agent picker and the gallery set it before opening the page). */
    var tab by mutableStateOf(StudioTab.AGENTS)

    private var dialog by mutableStateOf<AgentDialog?>(null)
    private var fileDialog by mutableStateOf<StudioFileDialog?>(null)
    private var shareReport by mutableStateOf<AgentPublish?>(null)

    /** The builder of [a], or of a new agent (null), pre-filled with [draft]. */
    fun edit(a: ChatAgent?, draft: AgentForm? = null) { dialog = AgentDialog.Edit(a, draft) }

    fun delete(a: ChatAgent) { dialog = AgentDialog.Delete(a) }

    /** The builder of an agent known by id (an installed preset): from the list, else after a reload. */
    fun open(id: String) {
        val a = agents.find(id)
        if (a != null) edit(a) else { agents.refresh(); toast(texts.notFound) }
    }

    fun duplicate(a: ChatAgent) = agents.duplicate(a, texts.copyOf.fill(a.name)) { copy -> edit(copy) }

    fun hide(a: ChatAgent, hidden: Boolean) =
        agents.setHidden(a, hidden) { toast((if (hidden) texts.hidden else texts.shown).fill(a.name)) }

    fun export(a: ChatAgent) {
        studio?.export(a) { name, text -> fileDialog = StudioFileDialog.Export(a, name, text) }
    }

    fun importFile() { fileDialog = StudioFileDialog.Import }

    /** An entry of a gallery card's menu. */
    fun galleryAction(a: ChatAgent, act: GalleryAction) {
        when (act) {
            GalleryAction.EDIT -> edit(a)
            GalleryAction.DUPLICATE -> duplicate(a)
            GalleryAction.HIDE -> hide(a, true)
            GalleryAction.SHOW -> hide(a, false)
            GalleryAction.DELETE -> delete(a)
        }
    }

    /** What the Studio page does; [onClose] leaves it. Needs a [StudioViewModel]. */
    fun studioActions(onClose: () -> Unit): StudioActions {
        val studio = requireNotNull(studio) { "the Studio is not offered" }
        return StudioActions(
            onClose = onClose,
            onTab = { tab = it },
            onChat = hooks.onChat,
            onEdit = { a, form -> edit(a, form) },
            onOpen = ::open,
            onDuplicate = ::duplicate,
            onExport = ::export,
            onImport = ::importFile,
            onInstall = { presetId ->
                studio.install(presetId, lang) { a ->
                    agents.upsert(a)
                    toast(texts.installed.fill(a.name))
                    edit(a)
                }
            },
            onMakeAgent = { s: McpServer ->
                studio.agentFromServer(s.id, lang, find = agents::find) { target ->
                    when (target) {
                        is DraftTarget.Form -> edit(null, target.form)
                        is DraftTarget.Agent -> {
                            target.agent?.let { agents.upsert(it) }
                            if (target.installed) toast(texts.installed.fill(target.agent?.name.orEmpty()))
                            if (target.agent != null) edit(target.agent) else open(target.id)
                        }
                    }
                }
            },
            onLoad = { studio.loadTemplates(lang); agents.refresh() },
            onNotice = toast,
            onHide = ::hide,
            onDelete = ::delete,
        )
    }

    /**
     * DEBUG SEAM (`-eriDevPanel studio:edit` on iOS): one step of what a person does, for the screenshots of a simulator that
     * cannot be tapped. `new`, `edit`, `delete`, `export`, `import` or `tab=<presets|sources|skills>`; [agents] is the loaded list.
     */
    fun devStep(step: String, agents: List<ChatAgent>) {
        val own = agents.firstOrNull { it.editable }
        when {
            step == "new" -> edit(null)
            step == "edit" -> own?.let { edit(it) }
            step == "delete" -> own?.let { delete(it) }
            step == "export" -> own?.let { export(it) }
            step == "import" -> importFile()
            step.startsWith("tab=") -> StudioTab.entries.firstOrNull { it.name.equals(step.removePrefix("tab="), true) }?.let { tab = it }
        }
    }

    /** The builder, the delete confirmation and the publishing report. */
    @Composable
    fun Dialogs() {
        val ags by agents.state.collectLifecycle()
        val sts = studio?.state?.collectLifecycle()?.value
        when (val d = dialog) {
            is AgentDialog.Edit -> AgentEditor(
                existing = d.existing,
                catalogue = ags.catalogue,
                sharedAccounts = sharedAccounts,
                saving = ags.saving,
                // a source may have been added since the last time: the tools are fetched again
                onLoadCatalogue = { agents.loadCatalogue(force = studio != null) },
                share = ags.share,
                onLoadShare = { tools, people -> agents.loadSharePlan(tools, people) },
                initial = d.draft,
                studio = if (studio != null && sts != null) AgentEditorStudio(
                    templates = sts.templates?.templates.orEmpty(),
                    writing = sts.writing,
                    busy = sts.busy,
                    onLoad = { studio.loadTemplates(lang) },
                    onWrite = { form, done -> studio.write(form, lang, done) },
                    versions = sts.versions,
                    versionsLoading = sts.versionsLoading,
                    onVersions = { a -> studio.loadVersions(a.id) },
                    onCloseVersions = studio::closeVersions,
                    onRestore = { a, n ->
                        studio.restore(a.id, n) { restored ->
                            agents.upsert(restored)
                            toast(texts.restored.fill(n))
                            edit(restored)
                        }
                    },
                    onExport = ::export,
                ) else null,
                onDismiss = { dialog = null; studio?.closeVersions() },
                onSave = { form ->
                    agents.save(d.existing, form) { saved ->
                        toast(texts.saved)
                        saved.publish?.takeIf { it.issues().isNotEmpty() }?.let { shareReport = it }
                        hooks.onSaved(d.existing, saved)
                        dialog = null
                    }
                },
                onDelete = d.existing?.let { a -> { delete(a) } },
            )
            is AgentDialog.Delete -> ConfirmDialog(
                title = stringResource(Res.string.agents_delete),
                text = stringResource(Res.string.agents_delete_text, d.agent.name),
                confirm = stringResource(Res.string.delete),
                onDismiss = { dialog = null },
            ) {
                agents.delete(d.agent)
                hooks.onDeleted(d.agent)
            }
            null -> Unit
        }
        shareReport?.let { AgentShareReport(it) { shareReport = null } }
    }

    /** Export and import: the platform's own dialogs, over the builder. */
    @Composable
    fun FileDialogs(platform: StudioPlatform) {
        val sts = studio?.state?.collectLifecycle()?.value
        when (val sd = fileDialog) {
            is StudioFileDialog.Export -> platform.StudioExportDialog(sd.agent.name, sd.fileName, sd.text, onDismiss = { fileDialog = null })
            StudioFileDialog.Import -> if (studio != null) {
                platform.StudioImportDialog(busy = sts?.busy == true, onDismiss = { fileDialog = null }) { text ->
                    studio.import(text, onInvalid = { r -> toast(texts.invalid[r] ?: texts.invalid.getValue("shape")) }, lang = lang) { a ->
                        agents.upsert(a)
                        fileDialog = null
                        toast(texts.imported.fill(a.name))
                        edit(a)
                    }
                }
            }
            null -> Unit
        }
    }
}

/**
 * The [AgentStudio] of [agents] / [studio] (null = no Studio: only the builder). [toast] shows a line (Android: the system
 * toast; iOS: the line at the bottom of the panel).
 */
@Composable
fun rememberAgentStudio(
    agents: AgentsViewModel,
    studio: StudioViewModel?,
    sharedAccounts: List<String>,
    toast: (String) -> Unit,
    hooks: AgentStudioHooks,
    lang: String = remember { studioLang() },
): AgentStudio {
    val texts = AgentStudioTexts(
        saved = stringResource(Res.string.agents_saved),
        hidden = stringResource(Res.string.gallery_hidden_done),
        shown = stringResource(Res.string.gallery_shown_done),
        copyOf = stringResource(Res.string.gallery_copy_of),
        installed = stringResource(Res.string.studio_installed),
        imported = stringResource(Res.string.studio_imp_done),
        restored = stringResource(Res.string.studio_v_restored),
        notFound = stringResource(Res.string.error_not_found),
        invalid = mapOf(
            "size" to stringResource(Res.string.studio_imp_size),
            "json" to stringResource(Res.string.studio_imp_json),
            "shape" to stringResource(Res.string.studio_imp_shape),
            "name" to stringResource(Res.string.studio_imp_name),
        ),
    )
    val host = remember(agents, studio, lang) { AgentStudio(agents, studio, lang, toast, texts, hooks, sharedAccounts) }
    // the host is kept while the screen's lambdas change: it always calls the latest ones
    SideEffect { host.update(toast, texts, hooks, sharedAccounts) }
    return host
}
