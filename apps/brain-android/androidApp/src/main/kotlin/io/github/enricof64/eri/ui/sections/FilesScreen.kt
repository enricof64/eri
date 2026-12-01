// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiKnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.FilesController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSource
import io.github.enricof64.eri.brainshell.sections.FilesScreen as SharedFilesScreen

/** Documenti is `:core:brainshell`'s `FilesScreen` (SPEC 602); this is Android's part: the view model that holds its controller, and how a link opens. */
class FilesViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = FilesController(ApiKnowledgeBackend { repo.api() }, viewModelScope)

    // A search still running for the previous profile must not land in the new one's list.
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(source: FileSource, hits: List<FileHit>?, selected: FileHit?, doc: FileDoc?) = controller.preview(source, hits, selected, doc)
}

@Composable
fun FilesScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { FilesViewModel(app) }
    // Whose documents are "mine": the active profile's user (no hard-coded name).
    val me = app.profiles.state.collectAsStateWithLifecycle().value.active?.userId
    SharedFilesScreen(vm.controller, me, onOpenLink = { openLink(ctx, it) })
}
