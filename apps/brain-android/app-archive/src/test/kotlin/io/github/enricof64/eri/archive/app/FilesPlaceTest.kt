// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.shared.profile.Profile
import kotlin.test.Test
import kotlin.test.assertEquals

class FilesPlaceTest {
    @Test fun noProfileIsNotConnected() = assertEquals(FilesPlaceState.NotConnected, FilesPlace.state(null))

    @Test fun aProfileWithoutAnAddressHasNoServer() =
        assertEquals(FilesPlaceState.NoServer, FilesPlace.state(Profile(id = "b", name = "Empty", serverUrl = "")))

    @Test fun aBrainAddressBecomesTheFilesHost() =
        assertEquals(FilesPlaceState.Connected("files.example.test"), FilesPlace.state(Profile(id = "a", name = "Alice", serverUrl = "https://assist.example.test")))

    @Test fun anOwnFilesAddressWins() =
        assertEquals(
            FilesPlaceState.Connected("drive.example.test"),
            FilesPlace.state(Profile(id = "a", name = "Alice", serverUrl = "https://assist.example.test", filesUrl = "https://drive.example.test/")),
        )
}
