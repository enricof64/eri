// Android reference screenshots (docs/design/2026-11-16-ios-android-visual-parity.md).
// The JVM screenshot tests live in `src/testDebug/**/parity/**` of each app and are EXCLUDED from every normal test run:
// they only run with the lifecycle task `recordParityShots`:
//
//   ./gradlew recordParityShots -Pparity.out=/abs/dir        (all four apps; one Gradle at a time, see docs/dev/android.md)
//   ./gradlew :app-tasks:recordParityShots -Pparity.out=...  (one app)
//
// Applied from each app module with `apply(from = "../gradle/parity.gradle.kts")`.
val recording = gradle.startParameter.taskNames.any { it.substringAfterLast(':') == "recordParityShots" }
val outDir = providers.gradleProperty("parity.out").orElse(rootProject.layout.buildDirectory.dir("parity").map { it.asFile.absolutePath })

tasks.withType<Test>().configureEach {
    if (recording) {
        include("**/parity/**")
        environment("PARITY_SHOTS_DIR", outDir.get())
        outputs.upToDateWhen { false }
    } else {
        exclude("**/parity/**")
    }
}

tasks.register("recordParityShots") {
    group = "verification"
    description = "Renders the real Compose screens of this app on the JVM (Roborazzi) into -Pparity.out."
    dependsOn("testDebugUnitTest")
}
