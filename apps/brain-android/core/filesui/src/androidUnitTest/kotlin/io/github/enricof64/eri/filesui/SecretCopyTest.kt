// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class SecretCopyTest {
    @Test fun aCopiedSecretIsFlaggedSensitive() {
        val ctx = RuntimeEnvironment.getApplication()
        copySecretToClipboard(ctx, "secret", "example")
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        assertEquals("example", cm.primaryClip?.getItemAt(0)?.text?.toString())
        assertTrue(cm.primaryClipDescription?.extras?.getBoolean(ClipDescription.EXTRA_IS_SENSITIVE) == true)
    }
}
