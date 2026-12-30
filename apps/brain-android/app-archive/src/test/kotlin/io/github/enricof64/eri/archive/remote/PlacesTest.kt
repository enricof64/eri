// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class PlacesTest {
    @Test fun davFormRules() {
        assertNull(PlaceForm.checkDav("Home server", "https://files.example.org/dav/alice", "alice"))
        assertNull(PlaceForm.checkDav("LAN", "http://192.168.1.10/dav", "alice"))
        assertEquals(PlaceProblem.PLAIN_HTTP, PlaceForm.checkDav("x", "http://files.example.org/dav", "alice"))
        assertEquals(PlaceProblem.ADDRESS, PlaceForm.checkDav("x", "", "alice"))
        assertEquals(PlaceProblem.ADDRESS, PlaceForm.checkDav("x", "https://alice:pw@files.example.org", "alice"))
        assertEquals(PlaceProblem.NAME, PlaceForm.checkDav(" ", "https://files.example.org", "alice"))
        assertEquals(PlaceProblem.USER, PlaceForm.checkDav("x", "https://files.example.org", ""))
    }

    @Test fun smbFormRules() {
        assertNull(PlaceForm.checkSmb("NAS", "nas.local", "media", "alice"))
        assertEquals(PlaceProblem.ADMIN_SHARE, PlaceForm.checkSmb("NAS", "nas.local", "C$", "alice"))
        assertEquals(PlaceProblem.ADDRESS, PlaceForm.checkSmb("NAS", "smb://nas", "media", "alice"))
        assertEquals(PlaceProblem.SHARE, PlaceForm.checkSmb("NAS", "nas.local", "a/b", "alice"))
        assertEquals(PlaceProblem.USER, PlaceForm.checkSmb("NAS", "nas.local", "media", ""))
    }

    @Test fun theAddressIsNormalisedWithoutATrailingSlash() {
        assertEquals("https://files.example.org/dav", PlaceForm.davAddress("files.example.org/dav/"))
    }

    @Test fun theListHoldsNoPasswordAndTheSecretIsAlone() {
        val kv = InMemoryKeyValueStorage()
        val secrets = InMemorySecretStorage()
        var n = 0
        val store = PlaceStore(kv, secrets, { "p${++n}" })
        val saved = store.add(PlaceRecord("", PlaceRecord.Kind.WEBDAV, "Home server", "https://files.example.org/dav", "alice"), "s3cret-pass")
        assertEquals("p1", saved.id)
        assertFalse(kv.getString("archive-places")!!.contains("s3cret-pass"))
        assertEquals("s3cret-pass", store.password("p1"))
        assertEquals(listOf(saved), store.list())
    }

    @Test fun removingAPlaceRemovesItsSecret() {
        val secrets = InMemorySecretStorage()
        val store = PlaceStore(InMemoryKeyValueStorage(), secrets, { "id" })
        val a = store.add(PlaceRecord("", PlaceRecord.Kind.SMB, "NAS", "nas.local", "alice", "media"), "pw")
        store.remove(a.id)
        assertTrue(store.list().isEmpty())
        assertEquals("", store.password(a.id))
    }

    @Test fun anUnreadableListIsEmptyNotACrash() {
        val kv = InMemoryKeyValueStorage().also { it.putString("archive-places", "{not json") }
        assertTrue(PlaceStore(kv, InMemorySecretStorage(), { "x" }).list().isEmpty())
    }
}
