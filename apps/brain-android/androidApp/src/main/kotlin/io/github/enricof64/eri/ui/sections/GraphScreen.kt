// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiKnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.GraphController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphNode
import io.github.enricof64.eri.brainshell.sections.GraphScreen as SharedGraphScreen

/** Grafo is `:core:brainshell`'s `GraphScreen` (SPEC 602); this is Android's part: the view model that holds its controller. */
class GraphViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = GraphController(ApiKnowledgeBackend { repo.api() }, viewModelScope)

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(nodes: List<GraphNode>, trail: List<String>, entity: GraphEntity?) = controller.preview(nodes, trail, entity)
}

@Composable
fun GraphScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { GraphViewModel(app) }
    SharedGraphScreen(vm.controller)
}
