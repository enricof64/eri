// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import io.github.enricof64.eri.messaggi.R

/** ERI Phone's default application id (it is a build setting, see app-phone/build.gradle.kts). */
internal const val ERI_PHONE_PACKAGE = "io.github.enricof64.eri.phone"

/** The tel: intent that opens ERI Phone with [number] pre-filled (never dials by itself). */
internal fun dialIntent(number: String, pkg: String? = ERI_PHONE_PACKAGE): Intent =
    Intent(Intent.ACTION_DIAL, Uri.fromParts("tel", number.trim(), null)).apply {
        if (pkg != null) setPackage(pkg)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }

/** «Chiama»: opens ERI Phone on the conversation's number; any other dialer if ERI Phone is not installed; a short note if there is none. */
internal fun dialInEriPhone(context: Context, number: String) {
    try {
        context.startActivity(dialIntent(number))
    } catch (_: ActivityNotFoundException) {
        try {
            context.startActivity(dialIntent(number, pkg = null))
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(context, R.string.call_no_dialer, Toast.LENGTH_LONG).show()
        }
    }
}
