// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class FilesGateTest {
    private val readOnly = Capabilities(setOf(Capability.BROWSE, Capability.READ, Capability.NAME_SEARCH))

    @Test fun nativeOwnerSeesEverythingTheServerCanDo() {
        val a = FilesGate.allowedActions(Capabilities.NATIVE, SpaceRole.OWNER)
        assertTrue(FilesAction.SHARE_WITH_PEOPLE in a && FilesAction.UPLOAD in a && FilesAction.SYNC_FOLDER in a)
        // what the native server does not have stays hidden even for the owner
        assertFalse(FilesAction.ASK in a)
        assertFalse(FilesAction.CREATE_EXTERNAL_LINK in a)
    }

    @Test fun readOnlyMemberOnNativeSeesNoWriteOrShare() {
        val a = FilesGate.allowedActions(Capabilities.NATIVE, SpaceRole.READ)
        assertTrue(FilesAction.OPEN in a && FilesAction.SEARCH_NAME in a && FilesAction.PIN_OFFLINE in a && FilesAction.VIEW_VERSIONS in a)
        for (x in listOf(FilesAction.UPLOAD, FilesAction.CREATE_FOLDER, FilesAction.RENAME, FilesAction.MOVE, FilesAction.TRASH_ITEM, FilesAction.RESTORE_VERSION, FilesAction.SEE_MEMBERS, FilesAction.SHARE_WITH_PEOPLE, FilesAction.SYNC_FOLDER))
            assertFalse(x in a, "$x must be hidden for a reader")
    }

    @Test fun writerWritesButOnlyTheOwnerSharesAndSeesMembers() {
        val a = FilesGate.allowedActions(Capabilities.NATIVE, SpaceRole.WRITE)
        assertTrue(FilesAction.UPLOAD in a && FilesAction.TRASH_ITEM in a)
        assertFalse(FilesAction.SEE_MEMBERS in a)
        assertFalse(FilesAction.SHARE_WITH_PEOPLE in a)
    }

    @Test fun aBackendWithoutWriteHidesWriteEvenForTheOwner() {
        val a = FilesGate.allowedActions(readOnly, SpaceRole.OWNER)
        assertEquals(setOf(FilesAction.OPEN, FilesAction.BROWSE_FOLDER, FilesAction.SEARCH_NAME, FilesAction.PIN_OFFLINE), a)
    }

    @Test fun noCapabilitiesNoActions() {
        assertTrue(FilesGate.allowedActions(Capabilities.NONE, SpaceRole.OWNER).isEmpty())
    }

    @Test fun roleOfSpacePrefersTheStrongestFlag() {
        assertEquals(SpaceRole.OWNER, FilesGate.roleOf(Space("a", manage = true, writable = true)))
        assertEquals(SpaceRole.WRITE, FilesGate.roleOf(Space("a", writable = true)))
        assertEquals(SpaceRole.READ, FilesGate.roleOf(Space("a", role = "owner"))) // a word alone never grants
    }

    @Test fun unknownRoleWordIsRead() { assertEquals(SpaceRole.READ, SpaceRole.parse("admin")) }

    @Test fun gatedBackendRefusesWhatTheBackendLacks() = runTest {
        val g = GatedBackend(FakeBackend(readOnly))
        assertEquals(3, g.spaces().size)
        val e = assertFailsWith<FilesError.CapabilityMissing> { g.members("alice") }
        assertEquals(Capability.SHARE_WITH_PEOPLE, e.capability)
        assertFailsWith<FilesError.CapabilityMissing> { g.openUpload("alice", UploadRequest("0190c0de-0000-4000-8000-000000000001", "x.txt", 1)) }
        assertFailsWith<FilesError.CapabilityMissing> { g.ask("tax") }
    }

    @Test fun gatedBackendClampsPageSizeAndBatchSize() = runTest {
        val g = GatedBackend(FakeBackend())
        g.listFolder("alice", null, null, 1_000_000)
        assertFailsWith<IllegalArgumentException> { g.apply("alice", emptyList()) }
    }
}
