// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.shared.net.SectionsApi

/** What Finanza, Salute and Sistema read from the server (SPEC 601): a seam so the controllers are tested without a network. */
interface LifeBackend {
    /** The net worth with [days] days of history. */
    suspend fun finance(days: Int): Finance
    suspend fun health(limit: Int): Health
    suspend fun system(): SystemStatus
    /** The links and features card of Sistema; null = not known (the card is not shown). */
    suspend fun integrations(): Integrations?
}

/** The real thing: a [SectionsApi] per call (the profile can change under a screen). */
class ApiLifeBackend(private val api: suspend () -> SectionsApi) : LifeBackend {
    override suspend fun finance(days: Int) = api().finance(days)
    override suspend fun health(limit: Int) = api().health(limit = limit)
    override suspend fun system() = api().system()
    override suspend fun integrations(): Integrations? = api().integrations()
}

/** Reads a plain [SectionsBackend] (the dev fixture, the fakes of the tests): one length of history, no integrations. */
class SectionsLifeBackend(private val backend: SectionsBackend) : LifeBackend {
    override suspend fun finance(days: Int) = backend.finance()
    override suspend fun health(limit: Int) = backend.health()
    override suspend fun system() = backend.system()
    override suspend fun integrations(): Integrations? = null
}
