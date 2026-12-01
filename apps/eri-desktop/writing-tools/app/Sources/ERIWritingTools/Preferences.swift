// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import WritingToolsCore

/// Settings in UserDefaults (domain `com.eri.writing-tools`, the same keys `eri-text` reads with `defaults read`);
/// the token is in the Keychain, never here.
enum Preferences {
    static let d = UserDefaults(suiteName: "com.eri.writing-tools") ?? .standard

    static var server: String { get { d.string(forKey: "server") ?? "" } set { d.set(newValue, forKey: "server") } }
    static var localURL: String { get { d.string(forKey: "local") ?? "http://127.0.0.1:8181" } set { d.set(newValue, forKey: "local") } }
    static var localModel: String { get { d.string(forKey: "localModel") ?? "qwen-local" } set { d.set(newValue, forKey: "localModel") } }

    static func clientConfig() -> ClientConfig {
        ClientConfig(server: server, token: TokenStore.read(), localURL: localURL, localModel: localModel)
    }
}
