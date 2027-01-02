// SPDX-License-Identifier: MPL-2.0
import Foundation

// The host's menu as a list, so that its order can be tested without AppKit (docs/dev/eri-files-finder.md section 12.3).
// The menu is refreshed when it OPENS (`NSMenuDelegate.menuWillOpen`), from the files in the state folder, and the entries keep fixed places:
//   [guard notice, Restore, Allow, ---]   only when the guard stopped something, always at the TOP
//   state line, ---
//   Connect, Show spaces, Remove spaces, Open at login, ---
//   Quit
// so the actions never move, whatever the guard did in the meantime: only the block on top comes and goes.

public enum MenuAction: Equatable, Sendable { case restore, allow, connect, showSpaces, removeSpaces, openAtLogin, quit }

public enum MenuEntry: Equatable, Sendable {
    case notice(String)                              // disabled text
    case state(String)                               // disabled text
    case action(MenuAction, title: String, on: Bool) // `on`: a check mark (open at login)
    case separator
}

public enum MenuPlan {
    /// `refused`: the number in `guard-trip.json` (nil or 0: no notice). `language`: a BCP 47 code.
    public static func build(state: LinkState, refused: Int?, loginOn: Bool, language: String) -> [MenuEntry] {
        let mt = MenuTexts.forLanguage(language)
        var m: [MenuEntry] = []
        if let n = refused, n > 0 {
            let x = GuardTexts.forLanguage(language, count: n)
            m += [.notice(x.notice), .action(.restore, title: x.restore, on: false), .action(.allow, title: x.allow, on: false), .separator]
        }
        m += [.state("ERI Files: " + MenuTexts.state(state, language: language)), .separator]
        m += [.action(.connect, title: mt.connect, on: false), .action(.showSpaces, title: mt.showSpaces, on: false),
              .action(.removeSpaces, title: mt.removeSpaces, on: false), .action(.openAtLogin, title: mt.openAtLogin, on: loginOn), .separator]
        m.append(.action(.quit, title: mt.quit, on: false))
        return m
    }
}
