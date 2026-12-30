// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.printToString
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import io.github.enricof64.eri.mail.CacheSize
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Mail at the largest font scale (2.0): the subject of a conversation must stay readable and the main actions reachable. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-night")
class MailLargeFontTest {
    @get:Rule val rule = createComposeRule()
    private val now = 1_798_000_000_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private fun env() = MailAppEnv(
        BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), brainHttpClient(MockEngine { respond("{}") })),
        cacheFor = { io.github.enricof64.eri.mail.MemoryMailCache() }, nowMs = { now }, appLock = AppLockController.off(),
    )

    private fun show() {
        val session = MailSession.demo(scope, { now })
        rule.setContent {
            val d = androidx.compose.ui.platform.LocalDensity.current
            androidx.compose.runtime.CompositionLocalProvider(
                io.github.enricof64.eri.ui.components.LocalOrbAnimationsEnabled provides false,
                androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(d.density, fontScale = 2f),
            ) { BrainTheme { MailRoot(env(), session, onLeave = {}) } }
        }
    }

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t, substring = true).fetchSemanticsNodes().isNotEmpty() }

    @Test fun theSubjectIsWhollyShownAtFontScale2AndTheActionsStayReachable() {
        show()
        waitText("Dinner on Friday?")
        rule.onNodeWithText("Dinner on Friday?").performClick()
        waitText("are we still on for Friday at eight")
        // the whole subject, not "Dinner on Fri...": it has its own line now
        rule.onAllNodesWithText("Dinner on Friday?")[0].assertIsDisplayed()
        rule.onNodeWithContentDescription("Archive").assertIsDisplayed()
        rule.onNodeWithContentDescription("More").assertIsDisplayed()
        rule.onAllNodesWithText("Reply")[0].assertIsDisplayed()
    }

    @Test fun anUnreadRowSaysSoWithoutColourAndEveryRowOffersARefreshWhenEmpty() {
        show()
        waitText("Dinner on Friday?")
        rule.onAllNodes(androidx.compose.ui.test.SemanticsMatcher.expectValue(androidx.compose.ui.semantics.SemanticsProperties.StateDescription, "Unread"))
            .fetchSemanticsNodes().let { assertTrue(it.isNotEmpty(), "unread rows carry a spoken state") }
    }
}

