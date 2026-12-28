// SPDX-License-Identifier: MPL-2.0
import XCTest
final class QA: XCTestCase {
  let dir = ProcessInfo.processInfo.environment["QA_DIR"] ?? "/tmp/eri-ui-qa"
  let bid = ProcessInfo.processInfo.environment["QA_BID"] ?? "io.github.enricof64.eri.brain.ios"
  func shot(_ name: String) {
    let png = XCUIScreen.main.screenshot().pngRepresentation
    try? png.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
  }
  func log(_ line: String) {
    let f = "\(dir)/result.txt"
    let old = (try? String(contentsOfFile: f, encoding: .utf8)) ?? ""
    try? (old + line + "\n").write(toFile: f, atomically: true, encoding: .utf8)
  }
  func testScript() throws {
    let cfg = try String(contentsOfFile: "\(dir)/script.txt", encoding: .utf8)
    let lines = cfg.split(separator: "\n").map(String.init)
    let app = XCUIApplication(bundleIdentifier: bid)
    var args: [String] = []
    for l in lines {
      let p = l.split(separator: " ", maxSplits: 1).map(String.init)
      switch p[0] {
      case "args": args = p[1].split(separator: " ").map { String($0).replacingOccurrences(of: "~", with: " ") }
      case "launch": app.launchArguments = args; app.terminate(); app.launch()
      case "sleep": Thread.sleep(forTimeInterval: Double(p[1])!)
      case "tap": let xy = p[1].split(separator: " ").map { Double($0)! }; app.coordinate(withNormalizedOffset: CGVector(dx: xy[0], dy: xy[1])).tap()
      case "type": app.typeText(p[1])
      case "typeslow": for ch in p[1] { app.typeText(String(ch)); Thread.sleep(forTimeInterval: 0.05) }
      case "shot": shot(p[1])
      case "swipeup": app.swipeUp()
      case "openurl":
        // a custom-scheme link opened from outside the app: iOS asks «Open in <app>?» (SpringBoard), and the test accepts it
        XCUIDevice.shared.system.open(URL(string: p[1])!)
        let sb = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        let ok = sb.buttons.matching(NSPredicate(format: "label IN {'Open','Apri'}")).firstMatch
        if ok.waitForExistence(timeout: 6) { ok.tap() } else { log("openurl: no dialog for \(p[1])") }
      case "dismiss":
        // a system alert in SpringBoard (notifications, tracking, photos...): tap its first matching button, none = nothing to do
        let sb = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        let labels = p.count > 1 ? p[1].split(separator: "|").map(String.init) : ["Allow", "Allow While Using App", "OK", "Consenti", "Consenti mentre usi l’app"]
        let btn = sb.alerts.buttons.matching(NSPredicate(format: "label IN %@", labels)).firstMatch
        if btn.waitForExistence(timeout: 4) { let name = btn.label; btn.tap(); log("dismissed \(name)") }  // read the label BEFORE the tap: the alert is gone after it
      case "alive":
        // the app is still running (a crash while the script drove it shows up here); PASS/FAIL line in result.txt
        let up = app.state == .runningForeground || app.state == .runningBackground
        log((up ? "PASS " : "FAIL ") + "alive")
        XCTAssertTrue(up, "app is not running")
      case "expect":
        // the text is somewhere on screen (accessibility label contains it); the result goes to $QA_DIR/result.txt
        let hit = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] %@", p[1])).firstMatch.waitForExistence(timeout: 8)
        log((hit ? "PASS " : "FAIL ") + p[1])
        XCTAssertTrue(hit, "text not on screen: \(p[1])")
      default: break
      }
    }
  }
}
