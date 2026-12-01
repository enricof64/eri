// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiKnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.WikiController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.brainshell.sections.WikiScreen as SharedWikiScreen

/** Wiki is `:core:brainshell`'s `WikiScreen` (SPEC 602); this is Android's part: the view model that holds its controller, and how a link opens. */
class WikiViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = WikiController(ApiKnowledgeBackend { repo.api() }, viewModelScope)

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. [crumbs] are the names from the notebook's root down. */
    internal fun preview(
        notebooks: List<WikiNotebook>, notebook: WikiNotebook?, crumbs: List<String>, docs: List<WikiDocEntry>?,
        hits: List<WikiHit>? = null, openId: String? = null, openTitle: String = "", doc: WikiDoc? = null,
    ) = controller.preview(notebooks, notebook, crumbs, docs, hits, openId, openTitle, doc)
}

@Composable
fun WikiScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { WikiViewModel(app) }
    SharedWikiScreen(vm.controller, onOpenLink = { openLink(ctx, it) })
}
