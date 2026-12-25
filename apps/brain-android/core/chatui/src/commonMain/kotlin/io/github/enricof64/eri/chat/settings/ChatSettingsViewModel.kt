// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.model.AssistantNameInfo
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

interface ChatSettingsSource {
    suspend fun prefs(): ChatPrefs
    suspend fun setPrefs(p: ChatPrefs): ChatPrefs
    suspend fun integrations(): Integrations
    suspend fun chatModels(): CodeModelList
    /** The person's assistant name (`/v1/me`); null = this client cannot show it. */
    suspend fun assistantName(): AssistantNameInfo? = null
    /** `PUT /v1/me/assistant-name`; null name = back to the default. Returns the name now in force. */
    suspend fun setAssistantName(name: String?): AssistantNameInfo? = null
}

data class ChatSettingsState(
    val prefs: ChatPrefs? = null,
    val prefsError: String? = null,
    val integrations: Integrations? = null,
    val integrationsError: String? = null,
    val models: CodeModelList? = null,
    val saving: Boolean = false,
    val assistantName: AssistantNameInfo? = null,
    /** Why the last attempt to change the name failed (null = fine). */
    val assistantNameError: AssistantNameError? = null,
    val assistantNameSaving: Boolean = false,
)

/** A refused assistant name: caught on the phone ([problem]) or by the server (422, [serverCode]), or any other failure ([message]). */
data class AssistantNameError(val problem: AssistantNames.Problem? = null, val serverCode: String? = null, val message: String? = null)

class ChatSettingsViewModel(
    private val source: ChatSettingsSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {

    private val _state = MutableStateFlow(ChatSettingsState())
    val state: StateFlow<ChatSettingsState> = _state.asStateFlow()

    fun load() {
        viewModelScope.launch {
            try {
                val prefs = source.prefs()
                _state.value = _state.value.copy(prefs = prefs, prefsError = null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.value = _state.value.copy(prefsError = describe(e))
            }
        }

        viewModelScope.launch {
            try {
                val integrations = source.integrations()
                _state.value = _state.value.copy(integrations = integrations, integrationsError = null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.value = _state.value.copy(integrationsError = describe(e))
            }
        }

        viewModelScope.launch {
            try {
                source.assistantName()?.let { _state.value = _state.value.copy(assistantName = it) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // the name is an extra: without it the page still shows the rest
            }
        }

        viewModelScope.launch {
            try {
                val models = source.chatModels()
                _state.value = _state.value.copy(models = models)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Silently ignore model loading errors
            }
        }
    }

    /**
     * Saves the assistant's name ([raw] null or blank = back to the default). Checked on the phone first so the answer is
     * instant; the server validates again (422) and is the authority.
     */
    fun setAssistantName(raw: String?) {
        val wanted = raw?.trim()?.takeIf { it.isNotEmpty() }
        wanted?.let { n -> AssistantNames.precheck(n)?.let { _state.value = _state.value.copy(assistantNameError = AssistantNameError(problem = it)); return } }
        _state.value = _state.value.copy(assistantNameSaving = true, assistantNameError = null)
        viewModelScope.launch {
            try {
                val now = source.setAssistantName(wanted)
                _state.value = _state.value.copy(assistantName = now ?: _state.value.assistantName, assistantNameSaving = false)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val refused = e is BrainApiException && e.status == 422
                _state.value = _state.value.copy(
                    assistantNameSaving = false,
                    assistantNameError = AssistantNameError(serverCode = if (refused) (e as BrainApiException).code else null, message = if (refused) null else describe(e)),
                )
            }
        }
    }

    fun dismissAssistantNameError() { _state.value = _state.value.copy(assistantNameError = null) }

    fun setIronic(on: Boolean) = save { it.copy(ironicTone = on) to ChatPrefs(it.showThinking, ironicTone = on) }
    fun setShowThinking(on: Boolean) = save { it.copy(showThinking = on) to ChatPrefs(showThinking = on) }
    fun setReasoningDefault(on: Boolean) = save { it.copy(reasoningDefault = on) to ChatPrefs(it.showThinking, reasoningDefault = on) }
    /** null = back to the model's default (sent as "", which clears it). */
    fun setReasoningLevel(level: String?) = save { it.copy(reasoningLevel = level) to ChatPrefs(it.showThinking, reasoningLevel = level ?: "") }
    /** The language ERI writes in for the person (`it`|`en`|`fr`, else English). */
    fun setContentLanguage(code: String) = save { it.copy(contentLanguage = ContentLanguage.of(code)) to ChatPrefs(it.showThinking, contentLanguage = ContentLanguage.of(code)) }
    /** First use: a person who never chose gets their device language (when ERI writes it), saved once. */
    fun seedContentLanguage(deviceLanguage: String) {
        val p = _state.value.prefs ?: return
        if (p.contentLanguage == null && !seeded) { seeded = true; setContentLanguage(deviceLanguage) }
    }
    private var seeded = false
    /** SPEC §73.3: the pinned cloud models, in order (the whole list goes, so a reorder is one save). */
    fun setPinnedModels(ids: List<String>) = save { it.copy(pinnedModels = ids) to ChatPrefs(it.showThinking, pinnedModels = ids) }
    /** null = «Automatico» (sent as ""). */
    fun setDefaultModel(id: String?) = save { it.copy(defaultModel = id) to ChatPrefs(it.showThinking, defaultModel = id ?: "") }

    /**
     * Shown at once, then PUT with only the changed field (null fields are not
     * encoded, so the server keeps the others); the server's answer replaces
     * it, a failure restores what was there.
     */
    private fun save(change: (ChatPrefs) -> Pair<ChatPrefs, ChatPrefs>) {
        val before = _state.value.prefs ?: return
        val (shown, body) = change(before)
        _state.value = _state.value.copy(prefs = shown, prefsError = null)
        viewModelScope.launch {
            try {
                _state.value = _state.value.copy(prefs = source.setPrefs(body))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.value = _state.value.copy(prefs = before, prefsError = describe(e))
            }
        }
    }
}

class ApiChatSettingsSource(
    private val history: HistorySource,
    private val sections: suspend () -> io.github.enricof64.eri.shared.net.SectionsApi?,
    private val models: io.github.enricof64.eri.chat.conversation.ChatModelSource?,
    private val names: AssistantNameBackend? = null,
) : ChatSettingsSource {
    override suspend fun assistantName(): AssistantNameInfo? = names?.current()
    override suspend fun setAssistantName(name: String?): AssistantNameInfo? = names?.set(name)

    override suspend fun prefs(): ChatPrefs = history.chatPrefs()

    override suspend fun setPrefs(p: ChatPrefs): ChatPrefs = history.setChatPrefs(p)

    override suspend fun integrations(): Integrations {
        val s = sections()?.integrations() ?: throw BrainApiException(0, "no_profile", "")
        return s
    }

    override suspend fun chatModels(): CodeModelList {
        return models?.chatModelList() ?: CodeModelList()
    }
}

/** What the settings need to read and change the assistant's name (the app wires it to its repository, which also caches the name). */
interface AssistantNameBackend {
    suspend fun current(): AssistantNameInfo?
    suspend fun set(name: String?): AssistantNameInfo?
}

/** The languages ERI writes in (Language policy): the server refuses any other, so the apps normalise first. */
object ContentLanguage {
    val all = listOf("it", "en", "fr")
    fun of(tag: String?): String = tag?.lowercase()?.substringBefore('-')?.substringBefore('_')?.takeIf { it in all } ?: "en"
}
