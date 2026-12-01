// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlin.coroutines.EmptyCoroutineContext

/**
 * The scope a view model runs in when its host does not give one: what `viewModelScope` is (a supervisor job on the main
 * dispatcher, falling back to no dispatcher where there is no main one). A host that owns the scope (the iOS chat host,
 * whose tests drive a test scope) passes its own to the view model's `scope` parameter; it is cancelled with the view model.
 */
internal fun defaultViewModelScope(): CoroutineScope = CoroutineScope(
    SupervisorJob() + (runCatching { Dispatchers.Main.immediate }.getOrNull() ?: EmptyCoroutineContext),
)
