// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.data.ChannelStore
import kotlin.test.Test
import kotlin.test.assertEquals

class ChannelCodecTest {
    @Test fun channelCodecRoundTrip() {
        val m = mapOf("639980001" to "whatsapp", "333123456" to "whatsapp_ask")
        assertEquals(m, ChannelStore.Codec.decode(ChannelStore.Codec.encode(m)))
    }
}
