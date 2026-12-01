// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.domain.taskRef
import kotlin.test.Test
import kotlin.test.assertEquals

class TaskRefTest {
    @Test fun refIsTheServersHandle() {
        // sha1("<list>/<id>")[:6] of Python's hashlib, as brain-assist's model.task_ref computes it
        assertEquals("3b3208", taskRef("L", "a.ics"))
        assertEquals("748fdb", taskRef("x", "y"))
        assertEquals("b06f73", taskRef("work", "ticket-42.ics"))
        assertEquals("6205a8", taskRef("é", "ü")) // UTF-8 bytes
    }
}
