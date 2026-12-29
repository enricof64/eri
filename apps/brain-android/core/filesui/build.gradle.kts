// SPDX-License-Identifier: MPL-2.0
// :core:filesui — the screens of ERI Files (boards 1, 3 and 4 of the F5 plan: browse, search, preview), shared by Android and iOS.
// Compose Multiplatform over :core:files (the contract, the HTTP backend, the offline stores) and :core:designsystem (the ERI theme).
// Strings are Compose Resources (en + it), as in :core:phone; the error texts are generated from i18n/src/*/errors.json and a test
// keeps them in step. What needs the platform (local files for the viewers, the PDF pages, "open with") sits behind `LocalFileHost`.
// iOS: `IosLocalFileHost` (downloads, PDFKit through `IosPdfEngine`, Quick Look, the document picker) lives in iosMain.
import org.jetbrains.kotlin.gradle.plugin.mpp.KotlinNativeTarget

plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    // The iOS test binaries of this module link the SQLite driver of :core:store (IosFilesDbTest): the system SQLite, in every iOS SDK.
    targets.withType<KotlinNativeTarget>().configureEach {
        binaries.configureEach { linkerOpts("-lsqlite3") }
    }
    sourceSets {
        commonMain.dependencies {
            api(project(":core:files"))
            api(project(":core:devices"))
            api(project(":core:designsystem"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
        androidMain.dependencies {
            implementation(libs.kotlinx.coroutines.android)
            implementation(libs.androidx.core.ktx)
            implementation(libs.androidx.activity.compose)
            // The document scanner's live camera (Apache-2.0, no Google Play services); the same pinned version the other apps ship.
            implementation(libs.camera.camera2)
            implementation(libs.camera.lifecycle)
            implementation(libs.camera.view)
            // The OpenCV detector behind `DocumentDetector` (Android only; the pure-Kotlin detector in commonMain is the fallback).
            implementation(project(":core:scanengine"))
        }
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
            // The compose test library has no version of its own: the BOM of the other apps gives it (and espresso, the test runner).
            implementation(project.dependencies.platform(libs.compose.bom))
            implementation(libs.compose.ui.test.junit4)
            // registers the empty activity the compose rule starts
            implementation("androidx.compose.ui:ui-test-manifest")
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.filesui.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.filesui"
    testOptions.unitTests.isIncludeAndroidResources = true
}
