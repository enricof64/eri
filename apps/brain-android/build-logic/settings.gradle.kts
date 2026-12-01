// SPDX-License-Identifier: AGPL-3.0-only
// build-logic — convention plugins shared by every Android app in this build
// (Second Brain, ERI Chat, Notes later).
//
// Single source for compileSdk/minSdk/targetSdk, Java 17, APK versioning,
// signing and R8: each module applies `brain.android.application`,
// `brain.android.library` or `brain.kmp.library` instead of repeating them.
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
    versionCatalogs {
        create("libs") { from(files("../gradle/libs.versions.toml")) }
    }
}

rootProject.name = "build-logic"
include(":convention")
