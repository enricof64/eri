// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import android.content.ClipboardManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.phone.ui.copyToClipboard
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** A long-press on a phone number or e-mail in the contact card puts exactly that text on the clipboard. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = android.app.Application::class)
class CopyToClipboardTest {
    @Test fun putsTheValueOnTheClipboard() {
        val ctx = ApplicationProvider.getApplicationContext<Context>()
        copyToClipboard(ctx, "+33 6 12 34 56 78", "Copied")
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        assertEquals("+33 6 12 34 56 78", cm.primaryClip?.getItemAt(0)?.text?.toString())
    }
}
