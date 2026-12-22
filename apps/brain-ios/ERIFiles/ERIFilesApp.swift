// SPDX-License-Identifier: MPL-2.0
import SwiftUI
import ERIFilesShared

@main
struct ERIFilesApp: App {
    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-files) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
