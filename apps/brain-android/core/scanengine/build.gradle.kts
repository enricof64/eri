// SPDX-License-Identifier: MPL-2.0
// :core:scanengine — the OpenCV document-scanner engine of ERI Files (Android only, arm64-v8a in the app).
// Canny-based sheet detection, post-capture corner refinement, plausibility gate, deskew, white balance and shadow removal,
// sharpness gate and lens picker. Bitmap in, pixel-space corners out; it knows nothing about the screens or the session.
// Files derived from the OpenScan fork are Apache-2.0 per file (header in each file, NOTICE.md in this folder).
// The commonMain interface it plugs into is `DocumentDetector` in :core:filesui; the pure-Kotlin detector stays there as the fallback.
plugins {
    alias(libs.plugins.brain.android.library)
}

android {
    namespace = "io.github.enricof64.eri.core.scanengine"
    testOptions.unitTests.isReturnDefaultValues = true
    // The instrumentation run of the private gold corpus (GoldCorpusEval, scripts/scan-eval/run-gold.sh): androidTest only, nothing ships.
    // GoldCorpusEval is itself the instrumentation (a plain android.app.Instrumentation), so the test APK needs no androidx.test library.
    defaultConfig.testInstrumentationRunner = "io.github.enricof64.eri.scanengine.GoldCorpusEval"
}

dependencies {
    // Apache-2.0. The AAR carries native libraries for four ABIs; the app that uses this module keeps arm64-v8a only.
    api(libs.opencv)
    implementation(libs.androidx.core.ktx)

    testImplementation(kotlin("test"))
}
