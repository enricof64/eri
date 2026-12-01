// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.github.enricof64.eri.shared.spaces.WorkLensStore
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope

/**
 * What the screens and view models of ERI Brain need from the app that hosts them (SPEC 520): the profiles, the active
 * space, the HTTP client and the repositories built on them. Android's `AppContainer` implements it next to everything that
 * is only Android's (downloads, the on-device model, offline voice); the iOS app builds the same objects in `MainViewController`.
 * Common code takes this interface, never a `Context`.
 */
interface BrainServices {
    val profiles: ProfileStore
    val spaces: SpaceStore
    /** «Modalità Lavoro» per profile on this device (SPEC §131). */
    val workLens: WorkLensStore
    val http: HttpClient
    val repository: BrainRepository
    /** The sections' client of the active profile (Memorie, Agenda, Notifiche, the sections of «Altro»). */
    val sections: SectionsRepository
    /** Work that has to outlive a screen (e.g. registering a push endpoint). */
    val appScope: CoroutineScope
}
