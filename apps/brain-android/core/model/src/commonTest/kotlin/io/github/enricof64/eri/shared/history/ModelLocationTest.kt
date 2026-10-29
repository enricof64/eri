package io.github.enricof64.eri.shared.history

import kotlin.test.Test
import kotlin.test.assertEquals

// Fictional data only.
class ModelLocationTest {
    @Test fun aPlainRegistryModelRunsOnTheServer() {
        assertEquals(ModelLocation.SERVER, CodeModelInfo(id = "local-chat").location())
    }

    @Test fun aCloudOrPaidModelIsAnApi() {
        assertEquals(ModelLocation.API, CodeModelInfo(id = "x", cloud = true).location())
        assertEquals(ModelLocation.API, CodeModelInfo(id = "y", paid = true).location())
        assertEquals(ModelLocation.API, CodeModelInfo(id = "z", cloud = true, paid = true).location())
    }
}
