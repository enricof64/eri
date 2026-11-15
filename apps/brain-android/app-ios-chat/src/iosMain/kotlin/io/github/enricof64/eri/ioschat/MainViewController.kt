package io.github.enricof64.eri.ioschat

import androidx.compose.ui.window.ComposeUIViewController
import platform.UIKit.UIViewController

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController = ComposeUIViewController { ChatApp() }
