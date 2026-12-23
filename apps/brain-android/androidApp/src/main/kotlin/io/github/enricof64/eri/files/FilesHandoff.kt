// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.core.net.toUri
import io.github.enricof64.eri.BuildConfig

/**
 * A share offered to the person in ERI Files (`brain://files/invitations?id=N`) is answered in ERI Files, which owns the inbox: this app
 * only hands the link over, as an explicit intent to that app's package. Only the numeric id travels; the files app uses its own login.
 */
object FilesHandoff {
    fun intent(id: String?): Intent {
        val q = id?.takeIf { it.isNotEmpty() && it.length <= 18 && it.all(Char::isDigit) }?.let { "?id=$it" }.orEmpty()
        return Intent(Intent.ACTION_VIEW, "brain://files/invitations$q".toUri())
            .setPackage(BuildConfig.FILES_PACKAGE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }

    /** False when ERI Files is not installed (or refused the link). */
    fun open(context: Context, id: String?): Boolean = try {
        context.startActivity(intent(id))
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }
}
