// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.content.pm.PackageManager

/**
 * When an app DECLARES the CAMERA permission, the system refuses to start the camera app's ACTION_IMAGE_CAPTURE until the person has
 * granted it (SecurityException). When it does not declare it, no grant is needed. Only the first case has to ask.
 */
internal object ScanCameraGate {
    enum class Step { LAUNCH, ASK }

    fun step(declared: Boolean, granted: Boolean): Step = if (declared && !granted) Step.ASK else Step.LAUNCH

    @Suppress("DEPRECATION")
    fun declaresCamera(context: Context): Boolean = runCatching {
        val info = context.packageManager.getPackageInfo(context.packageName, PackageManager.GET_PERMISSIONS)
        info.requestedPermissions?.contains(android.Manifest.permission.CAMERA) == true
    }.getOrDefault(true)
}
