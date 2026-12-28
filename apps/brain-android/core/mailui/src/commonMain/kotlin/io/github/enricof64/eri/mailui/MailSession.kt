// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.ComposeController
import io.github.enricof64.eri.mail.FakeMailBackend
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailExtrasController
import io.github.enricof64.eri.mail.MailRepository
import io.github.enricof64.eri.mail.MemoryMailCache
import io.github.enricof64.eri.mail.NativeMailBackend
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.mail.MailCache
import kotlinx.coroutines.CoroutineScope

/** One signed-in profile (or the demo) with its controller. Built once per profile by the gate; [stop] is called when it goes away. */
class MailSession internal constructor(val controller: MailController, val repo: MailRepository, val demo: Boolean, val compose: ComposeController, val extras: MailExtrasController) {
    fun stop() = Unit

    companion object {
        /** Invented mailboxes in memory: nothing is read from a server or written to disk. */
        fun demo(scope: CoroutineScope, nowMs: () -> Long): MailSession {
            val repo = MailRepository(FakeMailBackend(nowMs), MemoryMailCache(), nowMs)
            return build(repo, scope, nowMs, demo = true)
        }

        /** The session of the active profile; throws when there is none (the gate only calls it with one). */
        suspend fun live(repository: BrainRepository, cache: (String) -> MailCache, scope: CoroutineScope, nowMs: () -> Long): MailSession {
            val call = repository.activeCall()
            val repo = MailRepository(NativeMailBackend(call.serverUrl, call.token, call.http), cache(call.profileId), nowMs)
            return build(repo, scope, nowMs, demo = false)
        }

        internal fun build(repo: MailRepository, scope: CoroutineScope, nowMs: () -> Long, demo: Boolean, c: MailController = MailController(repo, scope, nowMs = nowMs)): MailSession {
            // only a provider that REPLACES its draft is autosaved (the others would append a copy each time)
            val compose = ComposeController(repo.backend, scope, nowMs, replacesDraft = { id -> c.inbox.value.accounts.firstOrNull { it.id == id }?.provider == "gmail_api" },
                serverContacts = { c.inbox.value.features.contacts })
            return MailSession(c, repo, demo, compose, MailExtrasController(repo.backend, scope, onChanged = { c.refresh() }))
        }
    }
}
