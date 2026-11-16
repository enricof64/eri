import XCTest
final class QA: XCTestCase {
  let dir = ProcessInfo.processInfo.environment["QA_DIR"] ?? "/tmp/eri-ui-qa"
  let bid = ProcessInfo.processInfo.environment["QA_BID"] ?? "io.github.enricof64.eri.brain.ios"
  func shot(_ name: String) {
    let png = XCUIScreen.main.screenshot().pngRepresentation
    try? png.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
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
      default: break
      }
    }
  }
}
