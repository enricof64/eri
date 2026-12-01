// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Facet
import io.github.enricof64.eri.shared.model.MemoryConflict
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenance
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.ui.HomeScreen
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.sections.MemoriesViewModel
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate
import io.github.enricof64.eri.brainshell.nav.ShellTab
import io.github.enricof64.eri.brainshell.nav.SectionNav

/**
 * Memorie beyond the plain list of [BrainParityTest]: the category / tag chips, a memory open with its provenance card
 * (document, page, reliability, conflict, «Use the document») and a chat fact still to confirm. These are the parts the list shot
 * does not show, and the ones a move of the screen could break unseen.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h874dp-xxhdpi")
class MemoriesParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    @Before fun setUp() { SectionNav.consumeSection() }

    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()
    private fun meta(category: String, vararg tags: String, source: String? = null) = JsonObject(
        buildMap<String, JsonElement> {
            put("category", JsonPrimitive(category))
            put("tags", JsonArray(tags.map { JsonPrimitive(it) }))
            source?.let { put("source", JsonPrimitive(it)) }
        },
    )

    private val conflict = MemoryItem(
        "c1", memory = "The internet bill is 29 euros a month", userId = "sample", createdAt = d(-9), updatedAt = d(-2),
        metadata = meta("finance", "bills", "home", source = "paperless"),
        provenance = MemoryProvenance(
            kind = "document", docId = "paperless/contract", title = "Fibre%20contract", page = 3, confidence = 0.82, needsReview = true,
            conflicts = listOf(MemoryConflict(docId = "paperless/contract", title = "Fibre%20contract", page = 3, memoryValue = "29 euros", documentValue = "34 euros")),
        ),
    )
    private val chat = MemoryItem(
        "c2", memory = "Prefers tea over coffee in the afternoon", userId = "sample", createdAt = d(0),
        metadata = meta("personal", "habits"),
        provenance = MemoryProvenance(kind = "conversation", saidBy = "assistant", needsReview = true),
    )
    private val stated = MemoryItem(
        "c3", memory = "The cottage key is under the blue flowerpot", userId = "sample", createdAt = d(-5),
        metadata = meta("homelab"), provenance = MemoryProvenance(kind = "stated", confirmedAt = d(-5), inferred = false),
    )
    private val facets = MemoryFacets(
        categories = listOf(Facet("finance", 4), Facet("personal", 7), Facet("health", 2), Facet("homelab", 3)),
        tags = listOf(Facet("bills", 3), Facet("habits", 2), Facet("home", 5)),
    )

    private fun shoot(state: String, open: MemoryItem? = null, withFacets: Boolean = false) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val ctx = androidx.compose.ui.platform.LocalContext.current
                    val app = ctx.container
                    val todayVm = viewModel { TodayViewModel(app) }
                    val assistVm = viewModel { AssistViewModel(app, ctx.applicationContext) }
                    val mem = viewModel(key = "memories-") { MemoriesViewModel(app, null) }
                    LaunchedEffect(Unit) {
                        // the screen loads on its own (and fails: no profile); put the fixture back, in real time, until the shot
                        repeat(14) {
                            mem.preview(listOf(conflict, chat, stated), if (withFacets) facets else MemoryFacets())
                            if (open != null) mem.select(open)
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { kotlinx.coroutines.delay(250) }
                        }
                    }
                    HomeScreen(Profile("sample", "Dev"), todayVm, assistVm, onProfileClick = {}, initialTab = ShellTab.MEMORIE)
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain", state, lang, dark)
    }

    @Test fun memoriesFacets() = shoot("memories-facets", withFacets = true)
    @Test fun memoryConflict() = shoot("memory-conflict", open = conflict)
    @Test fun memoryChat() = shoot("memory-chat", open = chat)
}
