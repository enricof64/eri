// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import kotlin.test.Test
import kotlin.test.assertEquals

class StorageRulesTest {
    private fun root(id: String, kind: RootKind) = StorageRoot(id, kind, null, "/storage/$id", 1, 2)

    @Test fun thePhoneComesFirstThenTheOthersInTheSystemOrder() {
        val ordered = StorageRules.ordered(listOf(root("sd", RootKind.SD_CARD), root("usb", RootKind.USB), root("p", RootKind.PHONE)))
        assertEquals(listOf("p", "sd", "usb"), ordered.map { it.id })
    }

    @Test fun aVolumeIsToldByWhatTheSystemSays() {
        assertEquals(RootKind.PHONE, StorageRules.kindOf(true, false, "Internal storage"))
        assertEquals(RootKind.SD_CARD, StorageRules.kindOf(false, true, "SD card"))
        assertEquals(RootKind.USB, StorageRules.kindOf(false, true, "USB drive"))
        assertEquals(RootKind.OTHER, StorageRules.kindOf(false, false, null))
    }

    @Test fun allFilesAccessIsOnlyWhatThePersonGranted() {
        assertEquals(AccessMode.ALL_FILES, StorageRules.accessMode(true))
        assertEquals(AccessMode.LIMITED, StorageRules.accessMode(false))
    }

    @Test fun sizesAreShortAndLocaleFree() {
        assertEquals("999 B", StorageRules.size(999))
        assertEquals("1.5 KB", StorageRules.size(1500))
        assertEquals("12.0 GB", StorageRules.size(12_000_000_000))
        assertEquals("?", StorageRules.size(-1))
    }

    @Test fun anUnmountedVolumeIsNotReady() = assertEquals(false, StorageRoot("x", RootKind.SD_CARD, null, null, -1, -1).ready)
}
