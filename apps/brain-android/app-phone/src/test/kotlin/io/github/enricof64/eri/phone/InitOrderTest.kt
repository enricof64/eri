// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.T9Search
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * P2 1.0.1416 crashed at every launch (09/11): PhoneViewModel's init block combined three
 * StateFlows declared BELOW it — Kotlin initialises properties in source order, so they were
 * still null inside init (NPE in Flow.collect). Two guards:
 *
 * 1. a source rule for the whole app: in every class, every member property is declared
 *    before the first `init {` block (Robolectric is not in this build, so the ViewModel
 *    itself — it needs Android — is not constructed here);
 * 2. the T9 pipeline the init started, now its own class, runs on a test dispatcher.
 */
class InitOrderTest {
    private val prop = Regex("""^    (?:(?:private|internal|protected|public|override|open|@\w+(?:\([^)]*\))?)\s+)*(?:val|var|lateinit var)\s""")
    private val topLevel = Regex("""^(?:(?:private|internal|public|abstract|open|data|sealed|enum|inner)\s+)*(?:class|object|interface)\s""")

    @Test fun everyPropertyIsDeclaredBeforeInit() {
        val root = File("src/main/kotlin")
        assertTrue(root.isDirectory, "run from the module directory (Gradle does)")
        val offenders = mutableListOf<String>()
        root.walk().filter { it.extension == "kt" }.forEach { f ->
            var initAt = -1
            f.readLines().forEachIndexed { i, line ->
                if (topLevel.containsMatchIn(line)) initAt = -1
                if (line.startsWith("    init {")) { if (initAt < 0) initAt = i }
                else if (initAt >= 0 && prop.containsMatchIn(line)) offenders += "${f.path}:${i + 1}: ${line.trim()}"
            }
        }
        assertEquals(emptyList(), offenders, "properties declared after an init block")
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test fun t9PipelineSearchesTheLatestQuery() = runTest {
        val d = StandardTestDispatcher(testScheduler)
        val s = T9Search(this, d)
        val job = s.start()
        s.index(listOf(PhoneContact(1, "Maria Rinaldi", listOf("0639980001")), PhoneContact(2, "Bob", listOf("0639980002"))))
        s.query("6"); s.query("627")
        advanceUntilIdle()
        assertEquals(listOf("Maria Rinaldi"), s.hits.value.map { it.contact.name })
        s.query("")
        advanceUntilIdle()
        assertTrue(s.hits.value.isEmpty() && s.hasIndex)
        job.cancel()
    }
}
