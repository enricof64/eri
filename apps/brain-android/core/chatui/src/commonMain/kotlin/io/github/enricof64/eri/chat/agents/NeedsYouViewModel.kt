// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouRules
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * The «Serve a te» card of ERI Chat (brain-assist SPEC §421) for the active profile: loaded when the screen opens, when the
 * app comes back and when the drawer opens. `null` = the server does not offer it (the card is not drawn); a failed read
 * keeps what was shown ([NeedsYouRules.afterRead]).
 */
class NeedsYouViewModel(
    /** The read, in the phone's language (`it`, `en`…; the API sends only the ones the server knows). */
    private val read: suspend (lang: String?) -> NeedsYou?,
    private val lang: String?,
) : ViewModel() {
    private val _card = MutableStateFlow<NeedsYou?>(null)
    val card: StateFlow<NeedsYou?> = _card.asStateFlow()
    private var job: Job? = null

    init { refresh() }

    fun refresh() {
        job?.cancel()
        job = viewModelScope.launch {
            val r = try {
                Result.success(read(lang))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Result.failure(e)
            }
            _card.value = NeedsYouRules.afterRead(_card.value, r)
        }
    }
}
