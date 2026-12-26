// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiMemoriesBackend
import io.github.enricof64.eri.brainshell.sections.MemoriesController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.ui.today.ItFormat
import io.github.enricof64.eri.brainshell.sections.MemoriesScreen as SharedMemoriesScreen

/**
 * Memorie is `:core:brainshell`'s `MemoriesScreen` (SPEC 552); this is the part that is Android's: the view model that holds
 * its [controller] (one per space, reset when the profile changes) and how dates and scores read here.
 * [space] = the work space this view reads (the Lavoro shell's «Memorie», SPEC §131); null = personal.
 */
class MemoriesViewModel(app: AppContainer, space: String? = null) : SectionViewModel(app) {
    val controller = MemoriesController(
        ApiMemoriesBackend(api = { repo.api(space) }, scopeUsersOf = { repo.scopeUsers() }, space = space)
            // the copy on the phone answers when the server does not (personal memories only: a work space has its own scope)
            .let { b -> if (space == null) app.offlinePack?.wrap(b) ?: b else b },
        viewModelScope,
    )

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample memories, no server. */
    fun preview(items: List<MemoryItem>, facets: MemoryFacets) = controller.preview(items, facets)

    fun select(m: MemoryItem?) = controller.select(m)
}

@Composable
fun MemoriesScreen(space: String? = null) {
    val app = LocalContext.current.container
    val vm = viewModel(key = "memories-${space.orEmpty()}") { MemoriesViewModel(app, space) }
    SharedMemoriesScreen(vm.controller, dayLabel = { ItFormat.relativeDay(it) }, scoreLabel = { "%.2f".format(it) })
}

@Composable
fun MetaLine(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(0.35f))
        Text(value, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(0.65f))
    }
}
