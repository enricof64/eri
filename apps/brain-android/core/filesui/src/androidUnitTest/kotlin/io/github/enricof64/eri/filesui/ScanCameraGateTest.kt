// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlin.test.Test
import kotlin.test.assertEquals

class ScanCameraGateTest {
    @Test fun declaredAndNotGrantedAsksFirst() = assertEquals(ScanCameraGate.Step.ASK, ScanCameraGate.step(declared = true, granted = false))
    @Test fun grantedLaunches() = assertEquals(ScanCameraGate.Step.LAUNCH, ScanCameraGate.step(declared = true, granted = true))
    @Test fun notDeclaredNeedsNoGrant() = assertEquals(ScanCameraGate.Step.LAUNCH, ScanCameraGate.step(declared = false, granted = false))
}
