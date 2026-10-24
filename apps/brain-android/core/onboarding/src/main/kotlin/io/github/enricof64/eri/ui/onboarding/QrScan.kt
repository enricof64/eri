package io.github.enricof64.eri.ui.onboarding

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
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvites

/** Esito di una scansione: l'invito letto, oppure perché non c'è. */
sealed interface QrScanResult {
    data class Read(val parse: InviteParse) : QrScanResult
    data object Cancelled : QrScanResult
    data object CameraDenied : QrScanResult
}

private fun Context.hasCamera() =
    ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

/**
 * Scanner QR con ZXing (Apache-2.0, niente ML Kit/GMS). Il permesso CAMERA si
 * chiede SOLO qui, al tocco su «Scansiona un QR», mai all'avvio.
 * Restituisce la funzione da chiamare per avviare la scansione.
 */
@Composable
fun rememberQrScanner(onResult: (QrScanResult) -> Unit): () -> Unit {
    val ctx = LocalContext.current
    val scan = rememberLauncherForActivityResult(ScanContract()) { r ->
        val text = r?.contents
        onResult(if (text == null) QrScanResult.Cancelled else QrScanResult.Read(ProfileInvites.parse(text)))
    }
    val options = remember {
        ScanOptions()
            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            .setPrompt("Inquadra il QR di «Collega l'app» (dashboard → Impostazioni)")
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
