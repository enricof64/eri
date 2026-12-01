// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import ERIBrainShared

@main
struct ERIBrainApp: App {
    // APNs registration and notification taps (SPEC §460), apps/brain-ios/Shared/EriPush.swift
    @UIApplicationDelegateAdaptor(EriPushDelegate.self) private var pushDelegate

    var body: some Scene {
        WindowGroup {
            ComposeView()
                .ignoresSafeArea(.all)
                // `brain://…` links (a pairing invitation, a shortcut, a notification later): the Kotlin router decides what they open
                .onOpenURL { url in
                    _ = MainViewControllerKt.handleBrainLink(url: url.absoluteString)
                }
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-brain) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
