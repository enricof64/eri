// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalCreate
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.net.SectionsApi

/**
 * What Diario needs from a server, as Android's screen reads it (SPEC 604): a longer page of entries and the answer to a voice entry
 * (transcript, mood, facts kept). One port for both apps: Android builds [ApiJournalBackend] over the active profile (and the work space
 * of the Lavoro shell), iOS gets it through [SectionsBackend.journalPort].
 */
interface JournalBackend {
    suspend fun journal(limit: Int): List<JournalEntry>
    suspend fun addJournal(text: String)

    /** The audio goes to the server, which transcribes and files it; null = this backend has no answer to show. */
    suspend fun addJournalAudio(bytes: ByteArray, filename: String, mime: String): JournalAudioResult?
}

/** The real thing: a [SectionsApi] per call (the profile, or the space, can change under a screen). [sourceUi] says which app wrote it. */
class ApiJournalBackend(private val sourceUi: String, private val api: suspend () -> SectionsApi) : JournalBackend {
    override suspend fun journal(limit: Int) = api().journal(limit = limit)
    override suspend fun addJournal(text: String) { api().addJournal(JournalCreate(text.trim(), sourceUi = sourceUi)) }
    override suspend fun addJournalAudio(bytes: ByteArray, filename: String, mime: String) = api().addJournalAudio(bytes, filename, mime)
}

/** The same over a plain [SectionsBackend] (the dev fixture, the fakes of the tests): no answer to a voice entry. */
class SectionsJournalBackend(private val b: SectionsBackend) : JournalBackend {
    override suspend fun journal(limit: Int) = b.journal()
    override suspend fun addJournal(text: String) = b.addJournal(text)
    override suspend fun addJournalAudio(bytes: ByteArray, filename: String, mime: String): JournalAudioResult? { b.addJournalAudio(bytes); return null }
}
