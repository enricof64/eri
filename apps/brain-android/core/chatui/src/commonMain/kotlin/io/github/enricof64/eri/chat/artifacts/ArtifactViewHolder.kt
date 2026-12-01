// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chatui.artifacts.ArtifactSource
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel

/**
 * Keeps the shared [ArtifactViewerModel] (the artifact viewer's state and loading, `:core:chatui`) alive across rotations:
 * its coroutines run in this ViewModel's scope (SPEC 515; it was a full copy of the shared model before).
 */
class ArtifactViewHolder(source: ArtifactSource, describe: (Throwable) -> String, lang: String) : ViewModel() {
    val model = ArtifactViewerModel(viewModelScope, source, describe, lang)
}
