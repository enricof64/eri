// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.spaces

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.spaces.ProjectsAccess
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot

/**
 * Second Brain and spaces (SPEC §56, §131, 834). There is no active space and no mode: Progetti reads every work space and
 * names the space of each project, ticket or view it opens.
 */
object SecondBrainSpaces {
    /** Whether [section] is offered: «Spazi» needs the server's spaces, «Progetti» a work space; every other section always. */
    fun offered(section: AppSection, snapshot: SpaceSnapshot): Boolean = when (section) {
        AppSection.SPAZI -> snapshot.enabled
        AppSection.PROGETTI -> ProjectsAccess.available(snapshot)
        else -> true
    }
}

/** The active profile's spaces, refreshed from the server when the profile changes. */
@Composable
fun rememberSpaces(app: BrainServices): SpaceSnapshot {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val all by app.spaces.state.collectAsStateWithLifecycle()
    val pid = profiles.active?.id
    LaunchedEffect(pid) { if (pid != null) runCatching { app.repository.refreshSpaces() } }
    return pid?.let { all[it] } ?: SpaceSnapshot()
}
