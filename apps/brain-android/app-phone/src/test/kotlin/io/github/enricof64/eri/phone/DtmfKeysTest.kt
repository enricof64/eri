// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.ui.DtmfKeys
import org.junit.Assert.assertEquals
import org.junit.Test

class DtmfKeysTest {
    @Test fun keysNeverShrinkBelowTheTouchTarget() = assertEquals(48.dp, DtmfKeys.MIN_KEY)
}
