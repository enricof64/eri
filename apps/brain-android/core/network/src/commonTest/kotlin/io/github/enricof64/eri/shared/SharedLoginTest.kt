// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.FirstOfSecretStorage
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
import kotlin.test.assertTrue

/** A Keychain group that refuses every write (no entitlement, unsigned build): it reads back nothing. */
private class RefusingSecretStorage : SecretStorage {
    override fun get(key: String): String? = null
    override fun put(key: String, value: String) = Unit
    override fun remove(key: String) = Unit
}

/** A Keychain that answers with an error (e.g. errSecMissingEntitlement) to everything. */
private class ThrowingSecretStorage : SecretStorage {
    override fun get(key: String): String? = error("-34018")
    override fun put(key: String, value: String) = error("-34018")
    override fun remove(key: String) = error("-34018")
}

class SharedLoginTest {

    @Test fun legacyOnlyLoginSurvives() {
        val own = InMemorySecretStorage(); own.put("k", "old")
        val s = MigratingSecretStorage(RefusingSecretStorage(), own)
        assertEquals("old", s.get("k")); assertEquals("old", s.get("k"))
    }

    @Test fun sharedOnlyLoginWorks() {
        val shared = InMemorySecretStorage(); shared.put("k", "new")
        assertEquals("new", MigratingSecretStorage(shared, InMemorySecretStorage()).get("k"))
    }

    @Test fun aKeychainErrorFallsBackToTheLegacyItem() {
        val own = InMemorySecretStorage(); own.put("k", "old")
        val s = MigratingSecretStorage(ThrowingSecretStorage(), own)
        assertEquals("old", s.get("k"))
        assertEquals("old", own.get("k"))
        s.put("k2", "x")                                   // a failing primary never loses a new login either
        assertEquals("x", s.get("k2"))
        s.remove("k")                                      // and a failing store does not block the removal
        assertNull(own.get("k"))
    }

    @Test fun aLegacyErrorIsNotFatal() {
        assertNull(MigratingSecretStorage(InMemorySecretStorage(), ThrowingSecretStorage()).get("k"))
    }

    @Test fun legacyTokenInAnyOldGroupIsFound() {
        val own = InMemorySecretStorage(); val wildcard = InMemorySecretStorage()
        wildcard.put("k", "wild")
        val s = MigratingSecretStorage(InMemorySecretStorage(), FirstOfSecretStorage(listOf(own, wildcard)))
        assertEquals("wild", s.get("k"))
        assertNull(wildcard.get("k"))                      // moved only after the shared copy read back
        wildcard.put("j", "w"); s.remove("j"); assertNull(wildcard.get("j"))
    }

    @Test fun wildcardDefaultGroupGivesTheTeamPrefix() {
        assertEquals("ABCDE12345", KeychainGroups.teamPrefix("ABCDE12345.*", "io.github.enricof64.eri.chat.ios"))
        assertEquals("ABCDE12345.*", KeychainGroups.wildcard("ABCDE12345"))
    }

    @Test fun logoutWithNoTokenStillResetsTheState() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(Profile("p1", "Chiara", serverUrl = "https://assist.example.org"), null)   // profile, no token
        assertNull(store.token("p1"))
        val m = AccountManager(store, { _, _ -> error("not used") })
        m.logout("p1")
        assertTrue(store.state.value.profiles.isEmpty())
        assertNull(store.state.value.active)               // the UI shows the sign-in screen
    }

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
        brain.save(Profile("p1", "Alex", serverUrl = "https://assist.example.org", displayName = "Alex R."), "sbmcp_x")
        SharedLoginPublisher(brain, SharedLoginOffers(shared), "brain").sync()

        val offer = SharedLoginOffers(shared).read()!!
        assertEquals(SharedLoginOffer("Alex R.", "https://assist.example.org", "sbmcp_x", "brain"), offer)
        assertEquals("ERI Brain", offer.fromLabel)
    }

    @Test fun logoutClearsOnlyTheOwnOffer() = runTest {
        val shared = InMemorySecretStorage(); val offers = SharedLoginOffers(shared)
        val chat = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        chat.save(Profile("c1", "Alex", serverUrl = "https://assist.example.org"), "sbmcp_x")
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
