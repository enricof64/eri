// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.localbrain.BrainCacheSearch
import io.github.enricof64.eri.shared.localbrain.BrainCacheSnapshot
import io.github.enricof64.eri.shared.localbrain.CacheKinds
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalBrainError
import io.github.enricof64.eri.shared.localbrain.LocalBrainProtocol
import io.github.enricof64.eri.shared.localbrain.LocalBrainStatus
import io.github.enricof64.eri.shared.localbrain.LocalChatMessage
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest
import io.github.enricof64.eri.shared.localbrain.LocalTranscribeRequest
import io.github.enricof64.eri.shared.localbrain.OfflinePrompt
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only (Alice, Bob, a dentist in "Springfield").
class LocalBrainTest {

    private val snap = BrainCacheSnapshot()
        .with(CacheKinds.CONTACTS, listOf(
            CacheSnippet("", "Bob Rossi", "plumber · Rossi Idraulica"),
            CacheSnippet("", "Alice Verdi", "dentist in Springfield"),
        ), at = 1_000)
        .with(CacheKinds.TODAY, listOf(
            CacheSnippet("", "Dentista", "event 2026-10-08 10:00 – 2026-10-08 11:00, at Springfield"),
            CacheSnippet("", "Pay the gas bill", "task overdue, due 2026-10-05"),
        ), at = 2_000)
        .with(CacheKinds.MEMORIES, listOf(CacheSnippet("", "personal", "Alice's favourite café is Café Perché")), at = 3_000)

    @Test fun theProtocolRoundTripsEveryBody() {
        val st = LocalBrainStatus(modelReady = true, modelName = "Gemma 4 E2B", cache = snap.info())
        assertEquals(st, LocalBrainProtocol.decodeStatus(LocalBrainProtocol.encodeStatus(st)))
        val gen = LocalGenerateRequest(listOf(LocalChatMessage("system", "s"), LocalChatMessage("user", "hi")), maxTokens = 64)
        assertEquals(gen, LocalBrainProtocol.decodeGenerate(LocalBrainProtocol.encodeGenerate(gen)))
        val err = LocalBrainError(LocalBrainError.Codes.NO_MODEL, "x")
        assertEquals(err, LocalBrainProtocol.decodeError(LocalBrainProtocol.encodeError(err)))
        assertNull(LocalBrainProtocol.decodeStatus("not json"))
        // a newer provider's extra fields are ignored
        assertEquals(true, LocalBrainProtocol.decodeStatus("""{"model_ready":true,"gpu":"x"}""")?.modelReady)
    }

    @Test fun theSnapshotStampsKindAndTimeAndReportsFreshness() {
        val all = snap.all()
        assertTrue(all.filter { it.kind == CacheKinds.CONTACTS }.all { it.cachedAt == 1_000L })
        assertEquals(listOf("contacts" to 2, "memories" to 1, "today" to 2), snap.info().map { it.kind to it.count })
        assertEquals(snap, BrainCacheSnapshot.fromJson(snap.toJson()))
        assertEquals(BrainCacheSnapshot(), BrainCacheSnapshot.fromJson("{broken"))
    }

    @Test fun searchFindsByWordAccentAndPrefixAndBoostsTodayForDayQuestions() {
        val hits = BrainCacheSearch.search(snap.all(), CacheSearchRequest("chi è il mio dentist?"))
        assertEquals("Alice Verdi", hits.first().title)
        assertEquals("Café Perché", BrainCacheSearch.search(snap.all(), CacheSearchRequest("cafe perche")).first().text.substringAfter("is "))
        val today = BrainCacheSearch.search(snap.all(), CacheSearchRequest("cosa ho domani?"))
        assertTrue(today.isNotEmpty() && today.all { it.kind == CacheKinds.TODAY }, "$today")
        assertTrue(BrainCacheSearch.search(snap.all(), CacheSearchRequest("quantum physics")).isEmpty())
        assertEquals(listOf(CacheKinds.CONTACTS), BrainCacheSearch.search(snap.all(), CacheSearchRequest("Rossi", kinds = listOf(CacheKinds.CONTACTS))).map { it.kind })
    }

    @Test fun thePromptKeepsSnippetsWithinBudgetAndHistoryRecentAndStartingWithTheUser() {
        val many = (1..200).map { CacheSnippet(CacheKinds.MEMORIES, "fact $it", "x".repeat(300), cachedAt = it.toLong()) }
        val history = (1..40).flatMap { listOf(LocalChatMessage("user", "q$it " + "y".repeat(200)), LocalChatMessage("assistant", "a$it")) }
        val built = OfflinePrompt().build("SYS", "Cache:", history, "the question", many, date = { "d$it" })
        val sys = built.request.messages.first()
        assertEquals("system", sys.role)
        val block = sys.text.substringAfter("Cache:\n")
        assertTrue(OfflinePrompt.estimateTokens(block) <= 1_500 + built.used.size, "snippet block over budget")
        assertTrue(built.used.size in 5..30, "${built.used.size}")
        val turns = built.request.messages.drop(1)
        assertEquals("user", turns.first().role)
        assertEquals(LocalChatMessage("user", "the question"), turns.last())
        assertTrue(turns.dropLast(1).sumOf { OfflinePrompt.estimateTokens(it.text) + 4 } <= 1_000)
        assertTrue(turns.any { it.text.startsWith("q40") } && turns.none { it.text.startsWith("q1 ") }, "keeps the newest turns")
        assertTrue(built.estimatedTokens < 2_900)
        assertEquals(1L, OfflinePrompt.oldest(built.used))
    }

    @Test fun withoutSnippetsTheSystemPromptStaysBare() {
        val built = OfflinePrompt().build("SYS", "Cache:", emptyList(), "hi", emptyList(), date = { "" })
        assertEquals(listOf("SYS", "hi"), built.request.messages.map { it.text })
        assertTrue(built.used.isEmpty())
    }

    @Test fun dictationRequestAndSttFlagTravel() {
        val r = LocalTranscribeRequest(lang = "fr")
        assertEquals(r, LocalBrainProtocol.decodeTranscribe(LocalBrainProtocol.encodeTranscribe(r)))
        assertEquals(16_000, LocalBrainProtocol.decodeTranscribe("{}")?.sampleRate)
        // an older provider does not say it: no on-device dictation
        assertEquals(false, LocalBrainProtocol.decodeStatus("""{"model_ready":true}""")?.sttReady)
        assertEquals(true, LocalBrainProtocol.decodeStatus(LocalBrainProtocol.encodeStatus(LocalBrainStatus(sttReady = true)))?.sttReady)
        // the longest dictation fits a binder transaction (~1 MB)
        assertTrue(LocalBrainProtocol.MAX_TRANSCRIBE_SAMPLES * 2 < 1_000_000)
    }
}
