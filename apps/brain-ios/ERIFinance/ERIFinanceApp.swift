// SPDX-License-Identifier: MPL-2.0
import SwiftUI
import ERIFinanceShared

@main
struct ERIFinanceApp: App {
    var body: some Scene {
        WindowGroup {
            ComposeView().ignoresSafeArea(.all)
        }
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-finance) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
