// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.FolderSharingController
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull

class LostAnswerTest {
    @Test fun aNewFolderWaitsForTheNetworkWithTheSameOperation() {
        val op = FileOp.Mkdir("op-1", "Nova")
        val n = lostAnswer(op)
        assertIs<WriteNotice.Waiting>(n)
        // the same id is what makes the later resend safe: the server applies an operation once
        assertEquals("op-1", n.op.opId)
    }

    @Test fun otherWritesKeepTheCheckAgainQuestion() {
        assertIs<WriteNotice.Unknown>(lostAnswer(FileOp.RestoreTrash("op-2", 7)))
    }

    @Test fun anEmailIsNotASharingName() {
        assertNotNull(FolderSharingController.problem("luna@example.org"))
        assertNull(FolderSharingController.problem("luna"))
    }
}
