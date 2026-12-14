// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.agents.AgentLook
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.data.AutonomyCache
import io.github.enricof64.eri.chat.data.BlobAutonomyCache
import io.github.enricof64.eri.chat.data.InMemoryBlobStore
import io.github.enricof64.eri.chat.history.RowKind
import io.github.enricof64.eri.chat.ui.AgentPickerState
import io.github.enricof64.eri.chat.ui.RowLead
import io.github.enricof64.eri.shared.history.AgentAutonomyCaps
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.

/** Point 1: an agent chat keeps its agent icon even when `voice` is set (a dictated message is enough). */
class RowLeadTest {
    private val agentChat = HistoryConversation("c1", channel = "app", category = "chat", agentId = "ag_fin")
    private val plain = HistoryConversation("c2", channel = "app", category = "chat")

    @Test fun agentChatWinsOverVoiceAndTheMicBecomesAMarker() {
        val spoken = agentChat.copy(voice = true)
        assertEquals(RowLead.Lead.AGENT, RowLead.lead(spoken, RowKind.CHAT, hasProject = false))
        assertTrue(RowLead.voiceMarker(spoken, RowKind.CHAT, hasProject = false))
        // no voice: the agent icon, no marker
        assertEquals(RowLead.Lead.AGENT, RowLead.lead(agentChat, RowKind.CHAT, false))
        assertFalse(RowLead.voiceMarker(agentChat, RowKind.CHAT, false))
    }

    @Test fun aSpokenChatWithoutAnAgentKeepsTheVoiceIcon() {
        val spoken = plain.copy(voice = true)
        assertEquals(RowLead.Lead.VOICE, RowLead.lead(spoken, RowKind.CHAT, false))
        assertFalse(RowLead.voiceMarker(spoken, RowKind.CHAT, false))
        assertEquals(RowLead.Lead.KIND, RowLead.lead(plain, RowKind.CHAT, false))
    }

    @Test fun projectRowsAndOtherKindsAreUnchanged() {
        val spoken = agentChat.copy(voice = true)
        assertEquals(RowLead.Lead.PROJECT_BADGE, RowLead.lead(spoken, RowKind.PROJECT, hasProject = true))
        assertTrue(RowLead.voiceMarker(spoken, RowKind.PROJECT, true))
        assertEquals(RowLead.Lead.KIND, RowLead.lead(spoken, RowKind.CODE, false))
        assertFalse(RowLead.voiceMarker(spoken, RowKind.CODE, false))
        assertEquals(RowLead.Lead.KIND, RowLead.lead(spoken, RowKind.ASSISTANT, false))
    }
}

/** Point 2: the emoji reaches the app, and the picker is never silently empty. */
class AgentEmojiTest {
    @Test fun serverEmojiIsDecoded() {
        val a = BrainJson.decodeFromString(ChatAgent.serializer(), """{"id":"a1","name":"ERI Finance","emoji":"💰"}""")
        assertEquals("💰", a.emoji)
        assertEquals("💰", AgentLook.glyph(a, "ERI"))
    }

    @Test fun glyphFallsBackToTheInitialWhenTheEmojiIsMissingOrBlank() {
        assertEquals("F", AgentLook.glyph(ChatAgent("a", name = "ERI Finance"), "ERI"))
        assertEquals("F", AgentLook.glyph(ChatAgent("a", name = "ERI Finance", emoji = "  "), "ERI"))
        assertEquals("E", AgentLook.glyph(null, "ERI"))
    }

    private fun sections(vararg a: ChatAgent) = AgentGallery.sections(a.toList(), "", "ERI")

    @Test fun pickerStates() {
        val one = ChatAgent("a", name = "Chef", emoji = "🍳")
        assertEquals(AgentPickerState.LOADING, AgentPickerState.of(AgentsState(loading = true), sections()))
        assertEquals(AgentPickerState.LOADING, AgentPickerState.of(AgentsState(), sections()))
        assertEquals(AgentPickerState.ERROR, AgentPickerState.of(AgentsState(error = "offline"), sections()))
        assertEquals(AgentPickerState.EMPTY, AgentPickerState.of(AgentsState(loaded = true), sections()))
        // every agent hidden by the person = nothing to pick: said, not blank
        assertEquals(AgentPickerState.EMPTY, AgentPickerState.of(AgentsState(loaded = true, agents = listOf(one.copy(hidden = true))), sections(one.copy(hidden = true))))
        assertEquals(AgentPickerState.READY, AgentPickerState.of(AgentsState(loaded = true, agents = listOf(one)), sections(one)))
    }
}

/** Point 3: the drawer's Crew tile no longer depends on the Studio having been opened, and survives a restart. */
@OptIn(ExperimentalCoroutinesApi::class)
class AgentsAutonomyTest {
    private val source = FakeAgents()
    private val crewsOn = AgentAutonomyCaps(crews = true, roster = true)

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm(cache: AutonomyCache = io.github.enricof64.eri.chat.data.NoAutonomyCache) =
        AgentsViewModel(source, describe = { it.message ?: "error" }, autonomyCache = cache)

    @Test fun theFlagsAreReadAtStartWithoutOpeningTheStudio() = runTest {
        source.autonomy = crewsOn
        val v = vm()
        assertEquals(true, v.state.value.autonomy?.crews)
        assertEquals(1, source.catalogueCalls)
    }

    @Test fun theLastAnswerIsKeptAndShownWhileTheNewOneIsMissing() = runTest {
        val store = InMemoryBlobStore()
        source.autonomy = crewsOn
        vm(BlobAutonomyCache(store))
        assertTrue(store.blobs.isNotEmpty())
        // next run, offline: the kept copy is what the drawer draws, the tile does not vanish
        source.catalogueFails = true
        val v2 = vm(BlobAutonomyCache(store))
        assertEquals(true, v2.state.value.autonomy?.crews)
        assertNull(v2.state.value.catalogue)
        assertTrue(v2.state.value.error == null)
    }

    @Test fun theServerAnswerReplacesTheKeptCopy() = runTest {
        val store = InMemoryBlobStore()
        source.autonomy = crewsOn
        vm(BlobAutonomyCache(store))
        source.autonomy = AgentAutonomyCaps(crews = false)
        val v = vm(BlobAutonomyCache(store))
        assertEquals(false, v.state.value.autonomy?.crews)
        assertEquals(false, BlobAutonomyCache(store).load()?.crews)
    }

    @Test fun firstRunOfflineHasNoFlagsAndNoNotice() = runTest {
        source.catalogueFails = true
        val v = vm(BlobAutonomyCache(InMemoryBlobStore()))
        assertNull(v.state.value.autonomy)
        // retry (back online)
        source.catalogueFails = false
        source.autonomy = crewsOn
        v.loadCatalogue(quiet = true)
        assertEquals(true, v.state.value.autonomy?.crews)
    }

    @Test fun anUnreadableKeptCopyIsAMiss() = runTest {
        val store = InMemoryBlobStore()
        store.blobs["agents-autonomy.json"] = "{not json"
        assertNull(BlobAutonomyCache(store).load())
    }
}
