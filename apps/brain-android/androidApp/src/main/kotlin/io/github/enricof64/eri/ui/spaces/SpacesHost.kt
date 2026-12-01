// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.spaces

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.brainshell.spaces.SpacesController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.ui.sections.short
import io.github.enricof64.eri.brainshell.spaces.SpacesScreen as SharedSpacesScreen

/**
 * Sistema → Spazi is `:core:brainshell`'s `SpacesScreen` (SPEC 562); this is the part that is Android's: the view model that
 * keeps its [controller] for as long as the activity lives (the sections are not navigation destinations) and the line an
 * error reads as here.
 */
class SpacesViewModel(app: BrainServices) : ViewModel() {
    val controller = SpacesController(app, viewModelScope) { it.short() }
}

@Composable
fun SpacesScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { SpacesViewModel(app) }
    SharedSpacesScreen(vm.controller)
}
