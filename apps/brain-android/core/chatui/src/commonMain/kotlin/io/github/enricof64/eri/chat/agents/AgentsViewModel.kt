// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.chat.data.AutonomyCache
import io.github.enricof64.eri.chat.data.NoAutonomyCache
import io.github.enricof64.eri.shared.history.AgentAutonomyCaps
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentKnowledge
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.SharePlan
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Which tools an agent may use (SPEC §17.1): all of the user's, none, or a list. */
enum class ToolsMode { ALL, NONE, CUSTOM }

/**
 * What the agent editor edits. Pure: converted to and from the API shapes
 * here, unit-tested without Android.
 */
data class AgentForm(
    val name: String = "",
    val description: String = "",
    val emoji: String = "",
    val color: String? = null,
    val instructions: String = "",
    val model: String? = null,
    val toolsMode: ToolsMode = ToolsMode.ALL,
    val tools: Set<String> = emptySet(),
    /** One per line. */
    val starters: String = "",
    /** One per line: a document id, or a Nextcloud path starting with `/`. */
    val knowledge: String = "",
    val visibility: String = PRIVATE,
    /** SPEC §447: the persons chosen (visibility `people`). */
    val sharedWith: Set<String> = emptySet(),
    /** SPEC §447: services the administrator confirmed to share on their own access. */
    val shareHousehold: Set<String> = emptySet(),
    val owner: String? = null,
) {
    /** `people` needs at least one person (the server refuses an empty list). */
    val valid: Boolean get() = name.isNotBlank() && (visibility != PEOPLE || sharedWith.isNotEmpty())

    fun toWrite(): AgentWrite = AgentWrite(
        name = name.trim(),
        description = description.trim(),
        emoji = emoji.trim().ifEmpty { null },
        color = color?.takeIf { COLOR.matches(it) },
        instructions = instructions.trim(),
        model = model?.ifBlank { null },
        tools = when (toolsMode) {
            ToolsMode.ALL -> null
            ToolsMode.NONE -> emptyList()
            ToolsMode.CUSTOM -> tools.toList()
        },
        knowledge = knowledge.lines().mapNotNull { AgentKnowledge.fromLine(it) },
        starters = starters.lines().map { it.trim() }.filter { it.isNotEmpty() }.take(MAX_STARTERS),
        visibility = when (visibility) { EVERYONE, PEOPLE -> visibility; else -> PRIVATE },
        sharedWith = if (visibility == PEOPLE) sharedWith.sorted() else emptyList(),
        shareHousehold = if (visibility == EVERYONE || visibility == PEOPLE) shareHousehold.sorted() else emptyList(),
        owner = owner,
    )

    companion object {
        const val PRIVATE = "private"
        const val EVERYONE = "everyone"
        const val PEOPLE = "people"
        const val MAX_STARTERS = 8
        private val COLOR = Regex("^#[0-9a-fA-F]{6}$")

        fun of(a: ChatAgent?): AgentForm = if (a == null) AgentForm() else AgentForm(
            name = a.name,
            description = a.description,
            emoji = a.emoji.orEmpty(),
            color = a.color,
            instructions = a.instructions,
            model = a.model,
            toolsMode = a.tools.let { t ->
                when {
                    t == null -> ToolsMode.ALL
                    t.isEmpty() -> ToolsMode.NONE
                    else -> ToolsMode.CUSTOM
                }
            },
            tools = a.tools.orEmpty().toSet(),
            starters = a.starters.joinToString("\n"),
            knowledge = a.knowledge.joinToString("\n") { it.line },
            visibility = a.visibility,
            sharedWith = a.sharedWith.toSet(),
        )

        /** The avatar's glyph: the emoji, else the first letter of the name. */
        fun glyph(a: ChatAgent): String = a.emoji?.takeIf { it.isNotBlank() }
            ?: a.name.trim().firstOrNull()?.uppercase() ?: "?"

        /** Picker order: own agents, then shared accounts', then published ones; by name. */
        fun pickerOrder(list: List<ChatAgent>): List<ChatAgent> =
            list.filter { !it.archived }.sortedWith(compareBy<ChatAgent>({ if (!it.shared) 0 else if (it.editable) 1 else 2 }, { it.name.lowercase() }))
    }
}

data class AgentsState(
    val agents: List<ChatAgent> = emptyList(),
    val loading: Boolean = false,
    /** The list was read at least once (an empty list is then «no agents», not «not loaded»). */
    val loaded: Boolean = false,
    val error: String? = null,
    val catalogue: AgentCatalogue? = null,
    /**
     * What the server offers for autonomous agents (crews, roster, proposals inbox) as the screens should draw it:
     * the server's last answer, or, until the first answer of this run arrives, the copy kept on the device;
     * null only when neither exists (a first run). The drawer's tiles read THIS, never [catalogue]: the catalogue
     * is fetched by the Studio editor, so a tile gated on it appeared only after the Studio had been opened.
     */
    val autonomy: AgentAutonomyCaps? = null,
    val saving: Boolean = false,
    /** SPEC §447: the share plan; null = not an administrator (or not read yet): the sharing section stays hidden. */
    val share: SharePlan? = null,
)

/**
 * The agents of the active profile: the picker of a new chat and the
 * management screen (create, edit, delete). One instance per profile.
 */
class AgentsViewModel(
    private val source: AgentSource,
    private val autonomyCache: AutonomyCache = NoAutonomyCache,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(AgentsState())
    val state: StateFlow<AgentsState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    init {
        refresh()
        // the server's flags are read at start (not when the Studio is opened), after showing the last known ones
        viewModelScope.launch {
            val cached = autonomyCache.load()
            if (cached != null) _state.update { if (it.autonomy == null) it.copy(autonomy = cached) else it }
            loadCatalogue(quiet = true)
        }
    }

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val list = AgentForm.pickerOrder(source.list())
                _state.update { it.copy(agents = list, loading = false, loaded = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    /** Tools and models for the editor (fetched once; [force] after a tool source changed). */
    fun loadCatalogue(force: Boolean = false, quiet: Boolean = false) {
        if (_state.value.catalogue != null && !force) return
        viewModelScope.launch {
            try {
                val c = source.catalogue()
                _state.update { it.copy(catalogue = c, autonomy = c.autonomy) }
                autonomyCache.save(c.autonomy)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // a failed answer keeps what is shown (the kept copy); the background read stays silent
                if (!quiet) _notices.tryEmit(describe(e))
            }
        }
    }

    private var planJob: Job? = null

    /**
     * SPEC §447: reads the share plan for the tools / people being edited. A 403 means «not an
     * administrator»: the section is hidden, no error shown. Other failures also leave it hidden.
     */
    fun loadSharePlan(tools: List<String>?, sharedWith: List<String>?) {
        planJob?.cancel()
        planJob = viewModelScope.launch {
            try {
                val plan = source.sharePlan(tools, sharedWith)
                _state.update { it.copy(share = plan) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // keep what we had: a failed refresh must not hide a section that was shown
            }
        }
    }

    /** Creates ([existing] null) or updates an agent; [onSaved] gets the stored one. */
    fun save(existing: ChatAgent?, form: AgentForm, onSaved: (ChatAgent) -> Unit = {}) {
        if (!form.valid || _state.value.saving) return
        _state.update { it.copy(saving = true) }
        viewModelScope.launch {
            try {
                val saved = if (existing == null) source.create(form.toWrite()) else source.update(existing.id, form.toWrite())
                _state.update { s ->
                    val rest = s.agents.filterNot { it.id == saved.id }
                    s.copy(agents = AgentForm.pickerOrder(rest + saved), saving = false)
                }
                onSaved(saved)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(saving = false) }
                _notices.tryEmit(describe(e))
            }
        }
    }

    fun delete(agent: ChatAgent) {
        viewModelScope.launch {
            try {
                source.delete(agent.id)
                _state.update { s -> s.copy(agents = s.agents.filterNot { it.id == agent.id }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** Hides/shows the agent in this user's gallery (per person, SPEC §17.6). */
    fun setHidden(agent: ChatAgent, hidden: Boolean, onDone: () -> Unit = {}) {
        replace(agent.copy(hidden = hidden))
        viewModelScope.launch {
            try {
                replace(source.setHidden(agent.id, hidden))
                onDone()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                replace(agent)
                _notices.tryEmit(describe(e))
            }
        }
    }

    /**
     * Picked in the gallery: first in «Recent» right away; the server records
     * it too (a turn would as well). Failures are silent: bookkeeping only.
     */
    fun markUsed(agent: ChatAgent, nowSeconds: Double = kotlin.time.Clock.System.now().toEpochMilliseconds() / 1000.0) {
        replace(agent.copy(lastUsedAt = nowSeconds))
        viewModelScope.launch {
            try {
                source.markUsed(agent.id)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    /** A private, editable copy named [name]; [onCopied] gets it (to open the editor). */
    fun duplicate(agent: ChatAgent, name: String, onCopied: (ChatAgent) -> Unit = {}) {
        viewModelScope.launch {
            try {
                val copy = source.duplicate(agent.id, name.take(80))
                _state.update { s -> s.copy(agents = AgentForm.pickerOrder(s.agents.filterNot { it.id == copy.id } + copy)) }
                onCopied(copy)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }

    /** An agent the Studio created or changed (install, import, restore): into the list. */
    fun upsert(a: ChatAgent) {
        _state.update { s -> s.copy(agents = AgentForm.pickerOrder(s.agents.filterNot { it.id == a.id } + a)) }
    }

    private fun replace(a: ChatAgent) {
        _state.update { s -> s.copy(agents = s.agents.map { if (it.id == a.id) a else it }) }
    }

    fun find(id: String?): ChatAgent? = id?.let { i -> _state.value.agents.firstOrNull { it.id == i } }
}
