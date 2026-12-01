// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.onboarding

import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_qr_prompt
import io.github.enricof64.eri.ui.resolveString
import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import io.github.enricof64.eri.shared.profile.ProfileInvites

private fun Context.hasCamera() =
    ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

/** ZXing (Apache-2.0, niente ML Kit/GMS). Il permesso CAMERA si chiede SOLO al tocco su «Scansiona un QR». */
@Composable
actual fun rememberQrScanner(onResult: (QrScanResult) -> Unit): () -> Unit {
    val ctx = LocalContext.current
    val scan = rememberLauncherForActivityResult(ScanContract()) { r ->
        val text = r?.contents
        onResult(if (text == null) QrScanResult.Cancelled else QrScanResult.Read(ProfileInvites.parse(text)))
    }
    val options = remember {
        ScanOptions()
            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            .setPrompt(resolveString(Res.string.onboarding_qr_prompt))
            .setBeepEnabled(false)
            .setOrientationLocked(false)
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) scan.launch(options) else onResult(QrScanResult.CameraDenied)
    }
    return {
        if (ctx.hasCamera()) scan.launch(options) else askCamera.launch(Manifest.permission.CAMERA)
    }
}
