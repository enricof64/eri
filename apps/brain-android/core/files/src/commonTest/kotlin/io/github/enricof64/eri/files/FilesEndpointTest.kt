// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.shared.profile.Profile
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class FilesEndpointTest {
    @Test fun anExplicitAddressWins() {
        assertEquals("https://files.example.test", FilesEndpoint.resolve("https://assist.other.test", "files.example.test/"))
    }

    @Test fun assistBecomesFiles() {
        assertEquals("https://files.example.test", FilesEndpoint.resolve("https://assist.example.test"))
        assertEquals("https://files.example.test:8443/x", FilesEndpoint.resolve("assist.example.test:8443/x/"))
    }

    @Test fun anyOtherHostIsTakenAsItIs() {
        assertEquals("https://brain.example.test", FilesEndpoint.resolve("https://brain.example.test/"))
        assertEquals("http://192.0.2.10:8795", FilesEndpoint.resolve("http://192.0.2.10:8795"))
    }

    @Test fun nothingReadableIsNull() {
        assertNull(FilesEndpoint.resolve("  "))
    }

    @Test fun aProfileWithoutTheFieldStillDecodes() {
        val p = FilesJson.decodeFromString(Profile.serializer(), """{"id":"p1","name":"Alice","server_url":"https://assist.example.test"}""")
        assertNull(p.filesUrl); assertEquals("https://files.example.test", FilesEndpoint.resolve(p))
        val q = FilesJson.decodeFromString(Profile.serializer(), """{"id":"p1","name":"Alice","files_url":"https://f.example.test"}""")
        assertEquals("https://f.example.test", FilesEndpoint.resolve(q))
    }
}
