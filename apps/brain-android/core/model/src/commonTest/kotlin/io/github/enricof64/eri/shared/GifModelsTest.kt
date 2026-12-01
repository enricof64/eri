// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.GifPage
import io.github.enricof64.eri.shared.model.GifStatus
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §708: the new GIF fields are optional, so an older server still decodes. Field names written by hand. */
class GifModelsTest {
    @Test fun urlsAreOptional() {
        val old = BrainJson.decodeFromString(GifPage.serializer(), """{"items":[{"id":"1","mime":"image/gif","url":"/v1/gifs/media/a","preview_url":"/v1/gifs/media/b"}]}""")
        assertTrue(old.items[0].urls.isEmpty())
        val new = BrainJson.decodeFromString(GifPage.serializer(), """{"items":[{"id":"1","url":"/v1/gifs/media/a","urls":{"gif":"/v1/gifs/media/a","mp4":"/v1/gifs/media/c"}}]}""")
        assertEquals("/v1/gifs/media/c", new.items[0].urls["mp4"])
    }

    @Test fun statusServerUploadDefaultsToOff() {
        assertFalse(BrainJson.decodeFromString(GifStatus.serializer(), """{"enabled":true,"provider":"klipy"}""").serverUpload)
        assertTrue(BrainJson.decodeFromString(GifStatus.serializer(), """{"enabled":true,"server_upload":true}""").serverUpload)
    }
}
