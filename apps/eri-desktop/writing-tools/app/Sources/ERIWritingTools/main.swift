// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import SwiftUI

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let panel = PanelController()
    var statusItem: NSStatusItem?
    var hotKey: HotKey?
    var settingsWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem?.button?.image = NSImage(systemSymbolName: "sparkles", accessibilityDescription: "ERI Writing Tools")
        let menu = NSMenu()
        menu.addItem(withTitle: L("Transform selection  (⌃⌥⌘W)"), action: #selector(transformSelection), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: L("Settings…"), action: #selector(openSettings), keyEquivalent: ",").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: L("Quit ERI Writing Tools"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        statusItem?.menu = menu
        hotKey = HotKey { [weak self] in self?.transformSelection() }
        NSApp.servicesProvider = self     // the Services entry «ERI Writing Tools» (Info.plist NSServices)
        if CommandLine.arguments.contains("--demo") {      // for screenshots and QA: synthetic text, no network
            panel.show(text: "ciao a tutti, ieri sono andato al mercato e o comprato delle mele", target: nil, saved: nil)
            panel.model.action = .correct
            panel.model.result = "Ciao a tutti, ieri sono andato al mercato e ho comprato delle mele."
            panel.model.phase = .done
        } else if Preferences.server.isEmpty { openSettings() }
    }

    /// Hotkey and menu: copy the selection of the frontmost app and open the panel.
    @objc func transformSelection() {
        let target = NSWorkspace.shared.frontmostApplication
        Task { @MainActor in
            if let (text, saved) = await SelectionBridge.copySelection() {
                panel.show(text: text, target: target, saved: saved)
            } else if !SelectionBridge.trusted {
                Notifier.post(L("Allow Accessibility to read the selection, or use the Services menu (right-click > Services)."))
            } else {
                Notifier.post(L("No text is selected."))
            }
        }
    }

    /// The Services entry: macOS hands the selection over on the pasteboard, no Accessibility permission needed.
    @objc func openFromService(_ pboard: NSPasteboard, userData: String, error: AutoreleasingUnsafeMutablePointer<NSString>) {
        guard let text = pboard.string(forType: .string), !text.isEmpty else { return }
        let target = NSWorkspace.shared.frontmostApplication
        DispatchQueue.main.async { self.panel.show(text: text, target: target, saved: nil) }
    }

    @objc func openSettings() {
        if settingsWindow == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 500, height: 420), styleMask: [.titled, .closable],
                             backing: .buffered, defer: false)
            w.title = L("ERI Writing Tools Settings")
            w.contentView = NSHostingView(rootView: SettingsView())
            w.isReleasedWhenClosed = false
            w.center()
            settingsWindow = w
        }
        NSApp.activate(ignoringOtherApps: true)
        settingsWindow?.makeKeyAndOrderFront(nil)
    }
}

let app = NSApplication.shared
let delegate = MainActor.assumeIsolated { AppDelegate() }
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
