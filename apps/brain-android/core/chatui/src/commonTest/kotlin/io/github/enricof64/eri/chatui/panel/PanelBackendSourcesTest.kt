// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import kotlin.test.Test
import kotlin.test.assertNotNull
import kotlin.test.assertSame

/**
 * The Agents and Studio pages key `remember(source)` on these. A getter that builds a new source per read makes
 * a new key per recomposition: the view models were rebuilt in a loop and the page flickered.
 */
class PanelBackendSourcesTest {
    @Test
    fun sourcesAreStableAcrossReads() {
        val profiles = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        val repo = BrainRepository(profiles, brainHttpClient(MockEngine { respond("{}") }), null)
        val backend: PanelBackend = RepositoryPanelBackend(repo)
        assertNotNull(backend.agentSource)
        assertSame(backend.agentSource, backend.agentSource)
        assertNotNull(backend.studioSource)
        assertSame(backend.studioSource, backend.studioSource)
    }
}
