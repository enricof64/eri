// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.family

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.core.net.toUri
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.ChatLink

/**
 * «Chiedi a ERI» from another app of the family (ERI Note, ERI Task): opens
 * ERI Chat on a NEW chat with [draft] already in the composer
 * (`brain://chat` + `EXTRA_TEXT`, explicit package). Nothing is sent for the
 * person: they read it and press send.
 */
object ChatHandoff {
    fun intent(chatPackage: String, draft: String): Intent =
        Intent(Intent.ACTION_VIEW, "${BrainRoute.SCHEME}://chat".toUri())
            .setPackage(chatPackage)
            .putExtra(Intent.EXTRA_TEXT, draft)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    fun isInstalled(context: Context, chatPackage: String): Boolean =
        context.packageManager.getLaunchIntentForPackage(chatPackage) != null

    /** False when ERI Chat is missing (or refused to start). */
    fun open(context: Context, chatPackage: String, draft: String): Boolean = try {
        context.startActivity(intent(chatPackage, draft))
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }

    /** Where to get ERI Chat: its GitHub releases ([ChatLink.DOWNLOAD_URL]). */
    fun downloadPage(): String = ChatLink.DOWNLOAD_URL
}
