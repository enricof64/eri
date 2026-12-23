// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.FakeMailBackend
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.MailRepository
import io.github.enricof64.eri.mail.MemoryMailCache
import io.github.enricof64.eri.mail.NativeMailBackend
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.mail.MailCache
import kotlinx.coroutines.CoroutineScope

/** One signed-in profile (or the demo) with its controller. Built once per profile by the gate; [stop] is called when it goes away. */
class MailSession internal constructor(val controller: MailController, val repo: MailRepository, val demo: Boolean) {
    fun stop() = Unit

    companion object {
        /** Invented mailboxes in memory: nothing is read from a server or written to disk. */
        fun demo(scope: CoroutineScope, nowMs: () -> Long): MailSession {
            val repo = MailRepository(FakeMailBackend(nowMs), MemoryMailCache(), nowMs)
            return MailSession(MailController(repo, scope, nowMs), repo, demo = true)
        }

        /** The session of the active profile; throws when there is none (the gate only calls it with one). */
        suspend fun live(repository: BrainRepository, cache: (String) -> MailCache, scope: CoroutineScope, nowMs: () -> Long): MailSession {
            val call = repository.activeCall()
            val repo = MailRepository(NativeMailBackend(call.serverUrl, call.token, call.http), cache(call.profileId), nowMs)
            return MailSession(MailController(repo, scope, nowMs), repo, demo = false)
        }
    }
}
