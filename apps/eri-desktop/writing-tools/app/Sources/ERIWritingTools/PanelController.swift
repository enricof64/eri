// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import SwiftUI

/// A floating, non-activating panel: the app you were typing in stays frontmost, so the result is pasted back there.
final class FloatingPanel: NSPanel {
    override var canBecomeKey: Bool { true }
}

@MainActor
final class PanelController {
    let model = PanelModel()
    private var panel: FloatingPanel?
    private var target: NSRunningApplication?
    private var saved: SelectionBridge.Saved?

    init() {
        model.onClose = { [weak self] in self?.close(restoreClipboard: true) }
        model.onAccept = { [weak self] text in self?.accept(text) }
    }

    func show(text: String, target: NSRunningApplication?, saved: SelectionBridge.Saved?) {
        self.target = target; self.saved = saved
        model.start(text: text, canPasteBack: SelectionBridge.trusted)
        let p = panel ?? makePanel()
        panel = p
        if let screen = NSScreen.main {
            let f = p.frame
            p.setFrameOrigin(NSPoint(x: screen.visibleFrame.midX - f.width / 2, y: screen.visibleFrame.midY - f.height / 2 + 60))
        }
        p.makeKeyAndOrderFront(nil)
    }

    private func makePanel() -> FloatingPanel {
        let p = FloatingPanel(contentRect: NSRect(x: 0, y: 0, width: 640, height: 440),
                              styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel, .closable],
                              backing: .buffered, defer: false)
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.isFloatingPanel = true
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isMovableByWindowBackground = true
        p.isReleasedWhenClosed = false
        p.standardWindowButton(.closeButton)?.isHidden = true
        p.standardWindowButton(.miniaturizeButton)?.isHidden = true
        p.standardWindowButton(.zoomButton)?.isHidden = true
        let host = NSHostingView(rootView: PanelView(model: model))
        host.translatesAutoresizingMaskIntoConstraints = true
        p.contentView = host
        return p
    }

    private func accept(_ text: String) {
        let target = self.target, saved = self.saved
        panel?.orderOut(nil)
        Task { @MainActor in
            let pasted = await SelectionBridge.paste(text, into: target, restoring: saved)
            if !pasted { Notifier.post(L("The result is on your clipboard. Allow Accessibility in System Settings to paste it for you.")) }
        }
        self.saved = nil
    }

    private func close(restoreClipboard: Bool) {
        panel?.orderOut(nil)
        if restoreClipboard, let s = saved { SelectionBridge.restore(s) }
        saved = nil
    }
}

enum Notifier {
    static func post(_ message: String) {
        let script = "display notification \(quote(message)) with title \"ERI Writing Tools\""
        var err: NSDictionary?
        NSAppleScript(source: script)?.executeAndReturnError(&err)
    }
    private static func quote(_ s: String) -> String { "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\"" }
}
