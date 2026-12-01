// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.onboarding

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.shared.profile.InviteParse

/** Esito di una scansione: l'invito letto, oppure perché non c'è. */
sealed interface QrScanResult {
    data class Read(val parse: InviteParse) : QrScanResult
    data object Cancelled : QrScanResult
    data object CameraDenied : QrScanResult
}

/**
 * Scanner QR. Il permesso della fotocamera si chiede SOLO qui, al tocco su «Scansiona un QR», mai
 * all'avvio. Restituisce la funzione da chiamare per avviare la scansione.
 * Android: ZXing (Apache-2.0, niente ML Kit/GMS). iOS: AVFoundation (AVCaptureMetadataOutput).
 */
@Composable
expect fun rememberQrScanner(onResult: (QrScanResult) -> Unit): () -> Unit
