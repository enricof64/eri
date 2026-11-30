package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.KeychainGroups
import io.github.enricof64.eri.shared.profile.MigratingSecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.SecretStorage
import io.github.enricof64.eri.shared.profile.SharedLoginOffer
import io.github.enricof64.eri.shared.profile.SharedLoginOffers
import io.github.enricof64.eri.shared.profile.SharedLoginPublisher
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** A Keychain group that refuses every write (no entitlement, unsigned build): it reads back nothing. */
private class RefusingSecretStorage : SecretStorage {
    override fun get(key: String): String? = null
    override fun put(key: String, value: String) = Unit
    override fun remove(key: String) = Unit
}

class SharedLoginTest {

    @Test fun oldTokenIsReadFromTheOwnGroupAndMovedToTheSharedOne() {
        val shared = InMemorySecretStorage(); val own = InMemorySecretStorage()
        own.put("token.p1", "sbmcp_old")
        val s = MigratingSecretStorage(shared, own)
        assertEquals("sbmcp_old", s.get("token.p1"))
        assertEquals("sbmcp_old", shared.get("token.p1"))
        assertNull(own.get("token.p1"))
        assertEquals("sbmcp_old", s.get("token.p1"))      // second read: already in the shared group
    }

    @Test fun sharedWinsOverOldWhenBothExist() {
        val shared = InMemorySecretStorage(); val own = InMemorySecretStorage()
        shared.put("k", "new"); own.put("k", "old")
        assertEquals("new", MigratingSecretStorage(shared, own).get("k"))
    }

    @Test fun writesGoToTheSharedGroupAndClearTheOldCopy() {
        val shared = InMemorySecretStorage(); val own = InMemorySecretStorage()
        own.put("k", "old")
        MigratingSecretStorage(shared, own).put("k", "new")
        assertEquals("new", shared.get("k"))
        assertNull(own.get("k"))
    }

    @Test fun withoutTheEntitlementTheLoginStaysInTheOwnGroup() {
        val own = InMemorySecretStorage()
        val s = MigratingSecretStorage(RefusingSecretStorage(), own)
        s.put("k", "tok")
        assertEquals("tok", own.get("k"))
        assertEquals("tok", s.get("k"))
    }

    @Test fun aFailedCopyKeepsTheOldToken() {
        val own = InMemorySecretStorage(); own.put("k", "old")
        val s = MigratingSecretStorage(RefusingSecretStorage(), own)
        assertEquals("old", s.get("k"))
        assertEquals("old", own.get("k"))                  // not dropped: the copy never read back
    }

    @Test fun logoutRemovesBothCopies() {
        val shared = InMemorySecretStorage(); val own = InMemorySecretStorage()
        shared.put("k", "a"); own.put("k", "b")
        val s = MigratingSecretStorage(shared, own)
        s.remove("k")
        assertNull(s.get("k"))
        assertNull(shared.get("k")); assertNull(own.get("k"))
    }

    @Test fun teamPrefixIsDerivedAtRuntime() {
        val bid = "io.github.enricof64.eri.chat.ios"
        assertEquals("ABCDE12345", KeychainGroups.teamPrefix("ABCDE12345.$bid", bid))
        assertEquals("ABCDE12345", KeychainGroups.teamPrefix("ABCDE12345.${KeychainGroups.SHARED_NAME}", bid))
        assertNull(KeychainGroups.teamPrefix(null, bid))
        assertNull(KeychainGroups.teamPrefix(bid, bid))                       // unsigned: no prefix
        assertNull(KeychainGroups.teamPrefix("abc.$bid", bid))                // not a team id
        assertEquals("ABCDE12345.${KeychainGroups.SHARED_NAME}", KeychainGroups.shared("ABCDE12345"))
        assertEquals("ABCDE12345.$bid", KeychainGroups.own("ABCDE12345", bid))
    }

    @Test fun anAppThatLogsInLeavesAnOfferTheOthersCanTake() = runTest {
        val shared = InMemorySecretStorage()
        val brain = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        brain.save(Profile("p1", "Enrico", serverUrl = "https://assist.example.org", displayName = "Enrico F."), "sbmcp_x")
        SharedLoginPublisher(brain, SharedLoginOffers(shared), "brain").sync()

        val offer = SharedLoginOffers(shared).read()!!
        assertEquals(SharedLoginOffer("Enrico F.", "https://assist.example.org", "sbmcp_x", "brain"), offer)
        assertEquals("ERI Brain", offer.fromLabel)
    }

    @Test fun logoutClearsOnlyTheOwnOffer() = runTest {
        val shared = InMemorySecretStorage(); val offers = SharedLoginOffers(shared)
        val chat = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        chat.save(Profile("c1", "Enrico", serverUrl = "https://assist.example.org"), "sbmcp_x")
        val pub = SharedLoginPublisher(chat, offers, "chat"); pub.sync()
        // another app has no profile: it must not wipe the chat's offer
        SharedLoginPublisher(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), offers, "notes").sync()
        assertEquals("chat", offers.read()?.from)
        chat.remove("c1"); pub.sync()
        assertNull(offers.read())
    }

    @Test fun aGarbledOfferIsIgnored() {
        val shared = InMemorySecretStorage(); shared.put("shared.login.v1", "{nope")
        assertNull(SharedLoginOffers(shared).read())
    }
}
