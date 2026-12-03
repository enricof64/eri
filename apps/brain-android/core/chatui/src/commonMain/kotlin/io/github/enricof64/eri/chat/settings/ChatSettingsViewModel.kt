// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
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
}

data class ChatSettingsState(
    val prefs: ChatPrefs? = null,
    val prefsError: String? = null,
    val integrations: Integrations? = null,
    val integrationsError: String? = null,
    val models: CodeModelList? = null,
    val saving: Boolean = false,
)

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
                val models = source.chatModels()
                _state.value = _state.value.copy(models = models)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Silently ignore model loading errors
            }
        }
    }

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
) : ChatSettingsSource {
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

/** The languages ERI writes in (Language policy): the server refuses any other, so the apps normalise first. */
object ContentLanguage {
    val all = listOf("it", "en", "fr")
    fun of(tag: String?): String = tag?.lowercase()?.substringBefore('-')?.substringBefore('_')?.takeIf { it in all } ?: "en"
}
