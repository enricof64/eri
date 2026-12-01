// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.spaces

import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SpacesApi
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceCandidate
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.shared.spaces.SpaceMemberBody
import io.github.enricof64.eri.shared.spaces.SpaceMemberPatch
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceRules
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SpacesUi(
    val enabled: Boolean = false,
    val spaces: List<Space> = emptyList(),
    val canCreate: Boolean = true,
    /** The open work space (detail page); null = the list. */
    val detail: Space? = null,
    val members: List<SpaceMember> = emptyList(),
    val projects: List<SpaceProject> = emptyList(),
    val candidates: List<SpaceCandidate> = emptyList(),
    /** null = the person may not list them (not the Code owner, older server). */
    val connections: List<CodeForgeConnection>? = null,
    val workInBrief: Boolean = false,
    val workInBriefKnown: Boolean = false,
    /** `personal` | `work` | `everywhere`; null = an older server without skill scopes. */
    val defaultScope: String? = null,
    /** Server administrators only; null = hidden. */
    val adminReadAll: Boolean? = null,
    val message: String? = null,
)

/**
 * Sistema → Spazi. Every call goes through the gateway as the person (SPEC §56):
 * management, preferences and the administrator's setting never carry the
 * work-space header ([SpaceRules.sendsHeader]).
 *
 * Common code (SPEC 562): it was Android's `SpacesViewModel`; the host owns [scope] (Android: the view model's, so the state
 * lives as long as the activity) and [describe] turns an error into the line shown to the person.
 */
class SpacesController(
    private val app: BrainServices,
    private val scope: CoroutineScope,
    private val describe: (Throwable) -> String,
) {
    private val _state = MutableStateFlow(SpacesUi())
    val state: StateFlow<SpacesUi> = _state.asStateFlow()

    init {
        // a new profile: the data is another person's (SPEC §131: no active space to follow)
        scope.launch {
            app.profiles.state.map { it.active?.id }.distinctUntilChanged().drop(1).collect { onProfileChanged() }
        }
        // The list mirrors the profile's SpaceStore snapshot, whoever refreshed
        // it (this screen, the lens, a deep link): a value read before the
        // server turned spaces on never stays on screen.
        scope.launch {
            combine(app.profiles.state, app.spaces.state) { p, all -> p.active?.id?.let { all[it] } }
                .distinctUntilChanged()
                .collect { snap ->
                    if (snap != null) _state.update {
                        it.copy(enabled = snap.enabled, spaces = snap.spaces)
                    }
                }
        }
        // No load here: this ViewModel lives as long as the activity (the
        // sections are not navigation destinations), so a load in `init` ran
        // once, maybe before the flip, and never again. The screen reloads on
        // every resume instead ([SpacesScreen]).
    }

    private fun onProfileChanged() { _state.value = SpacesUi(); reload() }

    private suspend fun api(): SpacesApi = app.repository.spacesApi()

    private suspend fun agenda(): AgendaApi? {
        val p = app.profiles.state.value.active ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return AgendaApi(p.serverUrl, token, app.http)
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    private fun fail(e: Throwable) = _state.update { it.copy(message = describe(e)) }

    private fun run(block: suspend () -> Unit) {
        scope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { fail(e) }
        }
    }

    private suspend fun loadList() {
        val snap = app.repository.refreshSpaces()
        _state.update { it.copy(enabled = snap?.enabled == true, spaces = snap?.spaces.orEmpty()) }
    }

    fun reload() = run {
        loadList()
        // each part on its own: one that is missing (older server, not allowed) hides only itself
        runCatching { agenda()?.prefs() }.getOrNull()?.let { p -> _state.update { it.copy(workInBrief = p.workInBrief, workInBriefKnown = true) } }
        runCatching { api().skillsDefaultScope() }.getOrNull()?.let { s -> _state.update { it.copy(defaultScope = s) } }
        val admin = try { api().adminSetting() } catch (e: BrainApiException) { null }
        _state.update { it.copy(adminReadAll = admin?.adminReadAll) }
    }

    fun open(id: String) = run {
        val s = _state.value.spaces.firstOrNull { it.id == id && SpaceRules.isWorkId(it.id) } ?: return@run
        _state.update { it.copy(detail = s, members = emptyList(), projects = emptyList(), connections = null) }
        loadDetail(s)
    }

    private suspend fun loadDetail(s: Space) {
        val a = api()
        val m = a.members(s.id)
        val p = a.projects(s.id)
        _state.update { it.copy(members = m.members, projects = p, detail = (it.detail ?: s).copy(adminReadAll = m.adminReadAll ?: s.adminReadAll)) }
        val conns = try { a.spaceConnections(s.id) } catch (e: BrainApiException) { null }
        _state.update { it.copy(connections = conns) }
    }

    fun close() = _state.update { it.copy(detail = null) }

    fun loadCandidates() = run {
        val s = _state.value.detail ?: return@run
        val c = api().candidates(s.id)
        _state.update { it.copy(candidates = c) }
    }

    fun create(name: String) = run {
        val s = api().create(name)
        loadList()
        val created = _state.value.spaces.firstOrNull { it.id == s.id } ?: s
        _state.update { it.copy(detail = created, members = emptyList(), projects = emptyList(), connections = null) }
        loadDetail(created)
    }

    fun rename(id: String, name: String) = run {
        val s = api().rename(id, name)
        _state.update { st -> st.copy(detail = st.detail?.copy(name = s.name), spaces = st.spaces.map { if (it.id == id) it.copy(name = s.name) else it }) }
        app.repository.refreshSpaces()
    }

    fun addMember(id: String, userId: String, role: String, scope: String, projects: List<String>, code: Boolean) = run {
        api().addMember(id, SpaceMemberBody(userId, role, scope, projects.takeIf { scope == "selected" }, code.takeIf { it }))
        _state.value.detail?.let { loadDetail(it) }
    }

    fun updateMember(id: String, userId: String, role: String, scope: String, projects: List<String>, code: Boolean) = run {
        api().updateMember(id, userId, SpaceMemberPatch(role, scope, projects.takeIf { scope == "selected" }, code))
        _state.value.detail?.let { loadDetail(it) }
    }

    fun removeMember(id: String, userId: String) = run {
        api().removeMember(id, userId)
        _state.value.detail?.let { loadDetail(it) }
    }

    fun createProject(id: String, name: String) = run {
        api().createProject(id, name)
        _state.value.detail?.let { loadDetail(it) }
    }

    fun setWorkInBrief(on: Boolean) = run {
        val p = agenda()?.updatePrefs(workInBrief = on) ?: return@run
        _state.update { it.copy(workInBrief = p.workInBrief) }
    }

    fun setDefaultScope(scope: String) = run {
        api().setSkillsDefaultScope(scope)
        _state.update { it.copy(defaultScope = scope) }
    }

    fun setAdminReadAll(on: Boolean) = run {
        val s = api().setAdminReadAll(on)
        _state.update { it.copy(adminReadAll = s.adminReadAll) }
    }
}
