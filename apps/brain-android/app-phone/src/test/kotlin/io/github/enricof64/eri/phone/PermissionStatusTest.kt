// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.ui.PermState
import io.github.enricof64.eri.phone.ui.PermissionStatus
import kotlin.test.Test
import kotlin.test.assertEquals

class PermissionStatusTest {
    @Test fun grantedWinsWhatever() {
        assertEquals(PermState.GRANTED, PermissionStatus.of(granted = true, canStillAsk = false))
        assertEquals(PermState.GRANTED, PermissionStatus.of(granted = true, canStillAsk = true))
    }
    @Test fun refusedButAskableIsNotGranted() = assertEquals(PermState.NOT_GRANTED, PermissionStatus.of(false, true))
    @Test fun neverAskedIsNotBlocked() = assertEquals(PermState.NOT_GRANTED, PermissionStatus.of(false, false, askedBefore = false))
    @Test fun refusedAndNotAskableIsBlocked() = assertEquals(PermState.BLOCKED, PermissionStatus.of(false, false))
}
