// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.ui.onboarding

import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_cancel
import io.github.enricof64.eri.ui.resolveString
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import io.github.enricof64.eri.shared.profile.ProfileInvites
import io.github.enricof64.eri.ui.platform.topViewController
import kotlinx.cinterop.useContents
import platform.AVFoundation.AVAuthorizationStatusAuthorized
import platform.AVFoundation.AVAuthorizationStatusNotDetermined
import platform.AVFoundation.AVCaptureConnection
import platform.AVFoundation.AVCaptureDevice
import platform.AVFoundation.AVCaptureDeviceInput
import platform.AVFoundation.AVCaptureMetadataOutput
import platform.AVFoundation.AVCaptureMetadataOutputObjectsDelegateProtocol
import platform.AVFoundation.AVCaptureOutput
import platform.AVFoundation.AVCaptureSession
import platform.AVFoundation.AVCaptureVideoPreviewLayer
import platform.AVFoundation.AVLayerVideoGravityResizeAspectFill
import platform.AVFoundation.AVMediaTypeVideo
import platform.AVFoundation.AVMetadataMachineReadableCodeObject
import platform.AVFoundation.AVMetadataObjectTypeQRCode
import platform.AVFoundation.authorizationStatusForMediaType
import platform.AVFoundation.requestAccessForMediaType
import platform.UIKit.UIButton
import platform.UIKit.UIButtonTypeSystem
import platform.UIKit.UIColor
import platform.UIKit.UIControlEventTouchUpInside
import platform.UIKit.UIAction
import platform.UIKit.UIModalPresentationFullScreen
import platform.UIKit.UIViewController
import platform.UIKit.UIControlStateNormal
import platform.darwin.DISPATCH_QUEUE_PRIORITY_DEFAULT
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_global_queue
import platform.darwin.dispatch_get_main_queue

// QR scanner on iOS (AVFoundation, no third-party code). It is a full-screen UIKit controller
// presented over the app, not a UIKitView inside Compose: nothing of the camera lives in the
// composition, so a recomposition can never tear the capture session down.
// The host app needs NSCameraUsageDescription in its Info.plist.

@Composable
actual fun rememberQrScanner(onResult: (QrScanResult) -> Unit): () -> Unit {
    val latest = rememberUpdatedState(onResult)
    return remember {
        {
            val deliver: (QrScanResult) -> Unit = { latest.value(it) }
            when (AVCaptureDevice.authorizationStatusForMediaType(AVMediaTypeVideo)) {
                AVAuthorizationStatusAuthorized -> present(deliver)
                AVAuthorizationStatusNotDetermined -> AVCaptureDevice.requestAccessForMediaType(AVMediaTypeVideo) { granted ->
                    dispatch_async(dispatch_get_main_queue()) {
                        if (granted) present(deliver) else deliver(QrScanResult.CameraDenied)
                    }
                }
                else -> deliver(QrScanResult.CameraDenied)
            }
        }
    }
}

private fun present(deliver: (QrScanResult) -> Unit) {
    val host = topViewController() ?: return deliver(QrScanResult.CameraDenied)
    val scanner = QrScannerViewController(deliver)
    scanner.modalPresentationStyle = UIModalPresentationFullScreen
    host.presentViewController(scanner, animated = true, completion = null)
}

private class QrScannerViewController(private val deliver: (QrScanResult) -> Unit) :
    UIViewController(nibName = null, bundle = null), AVCaptureMetadataOutputObjectsDelegateProtocol {

    private val session = AVCaptureSession()
    private var preview: AVCaptureVideoPreviewLayer? = null
    private var finished = false

    override fun viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor.blackColor
        val device = AVCaptureDevice.defaultDeviceWithMediaType(AVMediaTypeVideo)
        val input = device?.let { AVCaptureDeviceInput.deviceInputWithDevice(it, error = null) }
        val output = AVCaptureMetadataOutput()
        if (input == null || !session.canAddInput(input) || !session.canAddOutput(output)) {
            dispatch_async(dispatch_get_main_queue()) { finish(QrScanResult.CameraDenied) }
            return
        }
        session.addInput(input)
        session.addOutput(output)
        output.setMetadataObjectsDelegate(this, queue = dispatch_get_main_queue())
        output.metadataObjectTypes = listOf(AVMetadataObjectTypeQRCode)

        preview = AVCaptureVideoPreviewLayer(session = session).also {
            it.videoGravity = AVLayerVideoGravityResizeAspectFill
            view.layer.addSublayer(it)
        }
        val cancel = UIButton.buttonWithType(UIButtonTypeSystem)
        cancel.setTitle(resolveString(Res.string.onboarding_cancel), forState = UIControlStateNormal)
        cancel.setTitleColor(UIColor.whiteColor, forState = UIControlStateNormal)
        cancel.addAction(UIAction.actionWithHandler { finish(QrScanResult.Cancelled) }, forControlEvents = UIControlEventTouchUpInside)
        view.addSubview(cancel)
        cancelButton = cancel
    }

    private var cancelButton: UIButton? = null

    override fun viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
        val top = view.safeAreaInsets.useContents { top }
        cancelButton?.setFrame(platform.CoreGraphics.CGRectMake(16.0, top + 12.0, 96.0, 44.0))
    }

    override fun viewDidAppear(animated: Boolean) {
        super.viewDidAppear(animated)
        // startRunning() blocks: not on the main thread.
        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT.toLong(), 0u)) { session.startRunning() }
    }

    override fun captureOutput(
        output: AVCaptureOutput,
        didOutputMetadataObjects: List<*>,
        fromConnection: AVCaptureConnection,
    ) {
        val text = didOutputMetadataObjects.filterIsInstance<AVMetadataMachineReadableCodeObject>()
            .firstNotNullOfOrNull { it.stringValue }
        if (text != null) finish(QrScanResult.Read(ProfileInvites.parse(text)))
    }

    private fun finish(result: QrScanResult) {
        if (finished) return
        finished = true
        session.stopRunning()
        dismissViewControllerAnimated(true) { deliver(result) }
    }
}
