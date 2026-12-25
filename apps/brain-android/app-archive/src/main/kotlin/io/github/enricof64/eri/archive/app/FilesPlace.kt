// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.shared.profile.Profile

/** The state of the ERI Files place on the home screen. A pure function of the active profile. */
sealed interface FilesPlaceState {
    /** No profile: tap to connect. */
    data object NotConnected : FilesPlaceState
    /** A profile whose files server address cannot be worked out. */
    data object NoServer : FilesPlaceState
    data class Connected(val host: String) : FilesPlaceState
}

object FilesPlace {
    fun state(active: Profile?): FilesPlaceState {
        if (active == null) return FilesPlaceState.NotConnected
        val base = FilesEndpoint.resolve(active) ?: return FilesPlaceState.NoServer
        return FilesPlaceState.Connected(base.substringAfter("://").substringBefore('/'))
    }
}
