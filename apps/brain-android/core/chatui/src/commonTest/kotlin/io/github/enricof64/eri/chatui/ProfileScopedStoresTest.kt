// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.profileAgentFilterStore
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The unread state and the agent filter belong to one profile each, and the old global keys are carried over once. Invented data only. */
class ProfileScopedStoresTest {
    private class Mem : KeyValueStorage {
        val m = HashMap<String, String>()
        override fun getString(key: String) = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun twoProfilesWithTheSameChatIdDoNotShareSeenTimes() {
        val mem = Mem()
        val a = KeyValueChatSeenStore(mem, "profile-a") { 100.0 }
        a.markSeen("chat-1", 500.0)
        val b = KeyValueChatSeenStore(mem, "profile-b") { 200.0 }
        assertTrue(b.all().isEmpty(), "profile b has seen nothing")
        assertEquals(200.0, b.baseline)
        assertEquals(mapOf("chat-1" to 500.0), KeyValueChatSeenStore(mem, "profile-a") { 999.0 }.all())
        assertEquals(100.0, KeyValueChatSeenStore(mem, "profile-a") { 999.0 }.baseline, "the baseline is kept")
    }

    @Test fun theOldGlobalStateGoesToTheFirstProfileOnlyAndIsNotLost() {
        val mem = Mem()
        val old = KeyValueChatSeenStore(mem) { 50.0 }
        old.markSeen("chat-1", 70.0); old.markSeen("chat-2", 80.0)
        val first = KeyValueChatSeenStore(mem, "profile-a") { 300.0 }
        assertEquals(mapOf("chat-1" to 70.0, "chat-2" to 80.0), first.all())
        assertEquals(50.0, first.baseline)
        val second = KeyValueChatSeenStore(mem, "profile-b") { 400.0 }
        assertTrue(second.all().isEmpty(), "the second profile does not inherit the first one's state")
        assertEquals(400.0, second.baseline)
        assertNull(mem.m["eri.chat.seen.baseline"]); assertNull(mem.m["eri.chat.seen.index"]); assertNull(mem.m["eri.chat.seen.chat-1"])
        // reopening the first profile again changes nothing
        assertEquals(mapOf("chat-1" to 70.0, "chat-2" to 80.0), KeyValueChatSeenStore(mem, "profile-a") { 1.0 }.all())
    }

    @Test fun anAlreadyScopedProfileIsNotOverwrittenByTheOldKeys() {
        val mem = Mem()
        val a = KeyValueChatSeenStore(mem, "profile-a") { 10.0 }; a.markSeen("x", 5.0)
        KeyValueChatSeenStore(mem) { 20.0 }.markSeen("y", 9.0) // an unscoped store reappears
        assertEquals(mapOf("x" to 5.0), KeyValueChatSeenStore(mem, "profile-a") { 30.0 }.all())
    }

    @Test fun theAgentFilterIsPerProfileAndTheOldSelectionMovesOnce() {
        val mem = Mem()
        io.github.enricof64.eri.shared.history.KeyValueAgentFilterStore(mem).save(setOf("agent-1", "agent-2"))
        val a = profileAgentFilterStore(mem, "profile-a")
        assertEquals(setOf("agent-1", "agent-2"), a.load())
        val b = profileAgentFilterStore(mem, "profile-b")
        assertTrue(b.load().isEmpty())
        b.save(setOf("agent-9"))
        assertEquals(setOf("agent-1", "agent-2"), profileAgentFilterStore(mem, "profile-a").load())
        assertEquals(setOf("agent-9"), profileAgentFilterStore(mem, "profile-b").load())
        assertNull(mem.m["eri.chat.agent_filter"])
    }
}

class GalleryResumePrefsTest {
    private class Mem : KeyValueStorage {
        val m = HashMap<String, String>()
        override fun getString(key: String) = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun theChoiceSurvivesANewVisitAndIsPerProfile() {
        val mem = Mem()
        val a = io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(mem, "profile-a")
        assertEquals(false, a.get())
        a.set(true)
        assertEquals(true, io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(mem, "profile-a").get(), "a new visit reads it")
        assertEquals(false, io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(mem, "profile-b").get())
        a.set(false)
        assertEquals(false, io.github.enricof64.eri.chatui.panel.KeyValueGalleryResumePrefs(mem, "profile-a").get())
    }
}
