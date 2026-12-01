// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.studio

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.ToolsMode
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.McpAgentDraft
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.AgentVersion
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.history.InstructionsRequest
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/** What the Agent Studio needs beyond the agents list (SPEC §17.7, §19.8); a fake in tests. */
interface StudioSource {
    suspend fun templates(lang: String): AgentTemplates
    suspend fun hubCatalog(lang: String): HubCatalog
    suspend fun integrations(): Integrations
    suspend fun installPreset(id: String, lang: String? = null): ChatAgent
    suspend fun importPreset(preset: JsonObject, lang: String? = null): ChatAgent
    suspend fun export(id: String): JsonObject
    suspend fun versions(id: String): List<AgentVersion>
    suspend fun restoreVersion(id: String, n: Int): ChatAgent
    suspend fun writeInstructions(req: InstructionsRequest): String
    suspend fun agentDraft(serverId: String, lang: String): McpAgentDraft
}

/** The real one: the APIs of the ACTIVE profile. */
class ApiStudioSource(private val repository: BrainRepository, private val sections: suspend () -> SectionsApi? = { null }) : StudioSource {
    override suspend fun templates(lang: String) = repository.agents().templates(lang)
    override suspend fun hubCatalog(lang: String) = repository.agents().hubCatalog(lang)
    override suspend fun integrations(): Integrations =
        sections()?.integrations() ?: throw BrainApiException(0, "no_profile", "")
    override suspend fun installPreset(id: String, lang: String?) = repository.agents().installPreset(id, lang = lang)
    override suspend fun importPreset(preset: JsonObject, lang: String?) =
        repository.agents().importPreset(preset, lang = lang)
    override suspend fun export(id: String) = repository.agents().export(id)
    override suspend fun versions(id: String) = repository.agents().versions(id)
    override suspend fun restoreVersion(id: String, n: Int) = repository.agents().restoreVersion(id, n)
    override suspend fun writeInstructions(req: InstructionsRequest) = repository.agents().writeInstructions(req)
    override suspend fun agentDraft(serverId: String, lang: String) = repository.automation().agentDraft(serverId, lang)
}

data class StudioState(
    val templates: AgentTemplates? = null,
    val templatesLoading: Boolean = false,
    val catalog: HubCatalog? = null,
    val integrations: Integrations? = null,
    /** Versions of the agent open in the Versions dialog. */
    val versions: List<AgentVersion>? = null,
    val versionsLoading: Boolean = false,
    /** «Aiutami a scriverle» running. */
    val writing: Boolean = false,
    /** An install/import/export/restore running. */
    val busy: Boolean = false,
)

/** Where «Crea agente» from a tool source leads. */
sealed interface DraftTarget {
    /** An agent that exists (the packaged preset, installed now or before). */
    data class Agent(val agent: ChatAgent?, val id: String, val installed: Boolean) : DraftTarget
    /** A new agent pre-filled in the builder (nothing saved yet). */
    data class Form(val form: AgentForm) : DraftTarget
}

/**
 * The Agent Studio's server calls: templates and presets, install/import/
 * export, versions, the instructions writer, an agent from a tool source.
 * The agents list itself stays in AgentsViewModel (the gallery shares it):
 * results come back through callbacks so the caller updates it.
 */
class StudioViewModel(
    private val source: StudioSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(StudioState())
    val state: StateFlow<StudioState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    private fun fail(e: Exception) {
        if (e is CancellationException) throw e
        _notices.tryEmit(describe(e))
    }

    fun loadTemplates(lang: String, force: Boolean = false) {
        if (!force && (_state.value.templates != null || _state.value.templatesLoading)) return
        _state.update { it.copy(templatesLoading = true) }
        viewModelScope.launch {
            try {
                val t = source.templates(lang)
                _state.update { it.copy(templates = t, templatesLoading = false) }
            } catch (e: Exception) {
                _state.update { it.copy(templatesLoading = false) }
                fail(e)
            }
            // Load catalog and integrations separately, failures are silently ignored
            viewModelScope.launch {
                try {
                    val cat = source.hubCatalog(lang)
                    _state.update { it.copy(catalog = cat) }
                } catch (_: Exception) {
                    // Catalogo falls back to packaged presets
                }
            }
            viewModelScope.launch {
                try {
                    val int = source.integrations()
                    _state.update { it.copy(integrations = int) }
                } catch (_: Exception) {
                    // Strumenti falls back to no «Integrato» rows
                }
            }
        }
    }

    /** The integrations list alone (it carries the web address): idempotent, failures ignored like in `loadTemplates`. */
    fun loadIntegrations() {
        if (_state.value.integrations != null) return
        viewModelScope.launch {
            try {
                val int = source.integrations()
                _state.update { it.copy(integrations = int) }
            } catch (e: Exception) {
                if (e is CancellationException) throw e
            }
        }
    }

    private fun busy(block: suspend () -> Unit) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                block()
            } catch (e: Exception) {
                fail(e)
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    /** Installs a packaged preset (once per owner) and hands the new agent over. */
    fun install(id: String, lang: String, onDone: (ChatAgent) -> Unit) = busy {
        val a = source.installPreset(id, lang)
        onDone(a)
        refreshTemplates(lang)
    }

    private suspend fun refreshTemplates(lang: String) {
        try {
            val t = source.templates(lang)
            _state.update { it.copy(templates = t) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
        }
    }

    /**
     * Imports a preset file's [text] (always private). An unreadable file is
     * [onInvalid] with the reason (`size` · `json` · `shape` · `name`).
     */
    fun import(text: String, onInvalid: (String) -> Unit, lang: String? = null, onDone: (ChatAgent) -> Unit) {
        when (val p = Studio.parsePreset(text)) {
            is PresetParse.Invalid -> onInvalid(p.reason)
            is PresetParse.Ok -> busy { onDone(source.importPreset(p.preset, lang)) }
        }
    }

    /** The agent's preset as a file: [onDone] gets its name and text. */
    fun export(agent: ChatAgent, onDone: (String, String) -> Unit) = busy {
        val p = source.export(agent.id)
        onDone(Studio.exportFileName(agent.name), Studio.exportText(p))
    }

    fun loadVersions(agentId: String) {
        _state.update { it.copy(versions = null, versionsLoading = true) }
        viewModelScope.launch {
            try {
                val v = source.versions(agentId)
                _state.update { it.copy(versions = v, versionsLoading = false) }
            } catch (e: Exception) {
                _state.update { it.copy(versionsLoading = false) }
                fail(e)
            }
        }
    }

    fun closeVersions() = _state.update { it.copy(versions = null, versionsLoading = false) }

    /** Brings back version [n] (a new version: nothing is lost). */
    fun restore(agentId: String, n: Int, onDone: (ChatAgent) -> Unit) = busy {
        val a = source.restoreVersion(agentId, n)
        _state.update { it.copy(versions = null) }
        onDone(a)
    }

    /**
     * «Aiutami a scriverle»: drafts or improves the instructions from the
     * form; [onDone] gets the text (the form keeps the previous one for undo).
     */
    fun write(form: AgentForm, lang: String, onDone: (String) -> Unit) {
        if (_state.value.writing) return
        _state.update { it.copy(writing = true) }
        viewModelScope.launch {
            try {
                val text = source.writeInstructions(writerRequest(form, lang))
                if (text.isNotBlank()) onDone(text)
            } catch (e: Exception) {
                fail(e)
            } finally {
                _state.update { it.copy(writing = false) }
            }
        }
    }

    /**
     * «Crea agente» from a tool source: ERI's own servers point to their
     * packaged preset (opened when installed, installed otherwise); any other
     * server gives a pre-filled builder.
     */
    fun agentFromServer(serverId: String, lang: String, find: (String) -> ChatAgent?, onTarget: (DraftTarget) -> Unit) = busy {
        val d = source.agentDraft(serverId, lang)
        val preset = d.preset
        if (preset == null) {
            onTarget(DraftTarget.Form(Studio.formOf(d.agent)))
            return@busy
        }
        val t = source.templates(lang)
        _state.update { it.copy(templates = t) }
        val installed = t.presets.firstOrNull { it.id == preset }?.installedId
        if (installed != null) {
            onTarget(DraftTarget.Agent(find(installed), installed, installed = false))
        } else {
            val a = source.installPreset(preset, lang)
            onTarget(DraftTarget.Agent(a, a.id, installed = true))
            refreshTemplates(lang)
        }
    }

    companion object {
        /** The writer's input: what the person typed so far (blank fields left out). */
        fun writerRequest(f: AgentForm, lang: String) = InstructionsRequest(
            name = f.name.trim().ifEmpty { null },
            description = f.description.trim().ifEmpty { null },
            instructions = f.instructions.trim().ifEmpty { null },
            tools = when (f.toolsMode) {
                ToolsMode.CUSTOM -> f.tools.take(100)
                ToolsMode.NONE -> emptyList()
                ToolsMode.ALL -> null
            },
            starters = f.starters.lines().map { it.trim() }.filter { it.isNotEmpty() }.ifEmpty { null },
            lang = lang,
        )
    }
}
