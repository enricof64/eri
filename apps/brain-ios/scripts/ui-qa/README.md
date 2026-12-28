# UI QA harness (simulator, no accessibility permission)

A tiny XCUITest that launches an already installed ERI app with launch arguments and runs a script of taps and screenshots,
for the cases `simctl` cannot do (tap a text field to open the software keyboard, tap a card). The script file is
`$QA_DIR/script.txt`, one command per line: `args <launch arguments, "~" = space>`, `launch`, `sleep <s>`,
`tap <x> <y>` (0..1 of the screen), `type`/`typeslow <text>`, `swipeup`, `openurl <url>` (opens a `brain://` link from outside the app and accepts the system dialog «Open in …?»: it sits in SpringBoard, so the test taps its «Open»/«Apri» button), `dismiss [<button>|<button>]` (taps a system alert's button in SpringBoard, default Allow/OK; no alert = nothing), `alive` (PASS/FAIL: the app is still running, i.e. it did not crash), `expect <text>` (an element whose accessibility label contains the text is on screen, else the test fails; PASS/FAIL lines go to `$QA_DIR/result.txt`), `shot <name>` (writes `$QA_DIR/<name>.png`).

    ruby mkuitest.rb                       # makes ~/eri-ui-qa-project/QAUITests.xcodeproj (put QA.swift in QAUITests/ first)
    mkdir -p /tmp/eri-ui-qa && cp script.txt /tmp/eri-ui-qa/
    TEST_RUNNER_QA_BID=io.github.enricof64.eri.brain.ios TEST_RUNNER_QA_DIR=/tmp/eri-ui-qa \
      xcodebuild test -project QAUITests.xcodeproj -scheme QAUITests -destination "platform=iOS Simulator,id=<UDID>" CODE_SIGNING_ALLOWED=NO

Keep to a simulator of your own; with the Simulator window open the hardware keyboard may be connected (no software keyboard).

`deeplinks.txt` is a ready script for ERI Brain: it launches the app on the dev fixture (`-eriDevFixture YES`, no server) and opens `brain://today`, `brain://eri`,
`brain://memories`, `brain://journal`, `brain://notifications` and `brain://profiles` in turn, with a screenshot after each. Run it as above (`cp deeplinks.txt script.txt`).
The dialog button is localized: run with `args … -AppleLanguages (en)` (as the script does) or the label «Apri» is matched as well.
