# UI QA harness (simulator, no accessibility permission)

A tiny XCUITest that launches an already installed ERI app with launch arguments and runs a script of taps and screenshots,
for the cases `simctl` cannot do (tap a text field to open the software keyboard, tap a card). The script file is
`$QA_DIR/script.txt`, one command per line: `args <launch arguments, "~" = space>`, `launch`, `sleep <s>`,
`tap <x> <y>` (0..1 of the screen), `type`/`typeslow <text>`, `swipeup`, `shot <name>` (writes `$QA_DIR/<name>.png`).

    ruby mkuitest.rb                       # makes ~/eri-ui-qa-project/QAUITests.xcodeproj (put QA.swift in QAUITests/ first)
    mkdir -p /tmp/eri-ui-qa && cp script.txt /tmp/eri-ui-qa/
    TEST_RUNNER_QA_BID=io.github.enricof64.eri.brain.ios TEST_RUNNER_QA_DIR=/tmp/eri-ui-qa \
      xcodebuild test -project QAUITests.xcodeproj -scheme QAUITests -destination "platform=iOS Simulator,id=<UDID>" CODE_SIGNING_ALLOWED=NO

Keep to a simulator of your own; with the Simulator window open the hardware keyboard may be connected (no software keyboard).
