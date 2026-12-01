// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import SwiftUI
import WritingToolsCore

struct SettingsView: View {
    @State private var server = Preferences.server
    @State private var token = ""
    @State private var hasToken = TokenStore.read() != nil
    @State private var local = Preferences.localURL
    @State private var localModel = Preferences.localModel
    @State private var trusted = SelectionBridge.trusted

    var body: some View {
        Form {
            Section(L("ERI server")) {
                TextField("Address", text: $server, prompt: Text("https://your-eri-address"))
                HStack {
                    SecureField(L("App token"), text: $token, prompt: Text(hasToken ? L("Saved in the Keychain") : "sbmcp_…"))
                    Button(L("Save")) {
                        if !token.isEmpty { hasToken = TokenStore.save(token); token = "" }
                    }.disabled(token.isEmpty)
                }
                Text(L("The token is stored in the macOS Keychain (service eri-writing-tools), never in a file."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section(L("Offline fallback")) {
                TextField(L("Local server"), text: $local)
                TextField(L("Model name"), text: $localModel)
                Text(L("Used only when the ERI server does not answer. An OpenAI-compatible server such as the llama.cpp of the recovery kit."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section(L("Permissions")) {
                HStack {
                    Image(systemName: trusted ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(trusted ? .green : .orange)
                    Text(trusted ? L("Accessibility allowed: the selection is copied and the result pasted for you.")
                                 : L("Accessibility not allowed: use Services, and Accept copies the result."))
                    Spacer()
                    Button(L("Open…")) {
                        SelectionBridge.askForAccessibility()
                        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")!)
                    }
                }
                Text(L("Shortcut: Ctrl+Option+Cmd+W. It is also in the menu bar and in the Services menu."))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .frame(width: 500)
        .onChange(of: server) { Preferences.server = $0 }
        .onChange(of: local) { Preferences.localURL = $0 }
        .onChange(of: localModel) { Preferences.localModel = $0 }
        .onAppear { trusted = SelectionBridge.trusted }
    }
}
