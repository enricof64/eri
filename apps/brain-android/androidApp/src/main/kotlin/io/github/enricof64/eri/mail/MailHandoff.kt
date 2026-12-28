// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.core.net.toUri
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.shared.nav.MailLink

/**
 * A new-mail link (`brain://mail...`) is opened by ERI Mail, which owns mail and its notifications: this app only hands the link over, as
 * an explicit intent to that app's package. The link is re-built from the checked ids ([MailLink]), never forwarded as received.
 */
object MailHandoff {
    fun intent(link: MailLink): Intent =
        Intent(Intent.ACTION_VIEW, link.toUri().toUri())
            .setPackage(BuildConfig.MAIL_PACKAGE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)

    /** False when ERI Mail is not installed (or refused the link). */
    fun open(context: Context, link: MailLink): Boolean = try {
        context.startActivity(intent(link))
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }
}
