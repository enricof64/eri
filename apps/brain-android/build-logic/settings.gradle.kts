// SPDX-License-Identifier: MPL-2.0
// build-logic — convention plugins shared by every Android app in this build
// (Second Brain, ERI Chat, Notes later).
//
// Single source for compileSdk/minSdk/targetSdk, Java 17, APK versioning,
// signing and R8: each module applies `brain.android.application`,
// `brain.android.library` or `brain.kmp.library` instead of repeating them.
dependencyResolutionManagement {
    repositories {
        google()
        // CI only: Maven Central answers 429 to shared runners; Google's mirror of Central is asked first (a 404 falls through to Central).
        if (System.getenv("CI") != null) maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        gradlePluginPortal()
    }
    versionCatalogs {
        create("libs") { from(files("../gradle/libs.versions.toml")) }
    }
}

rootProject.name = "build-logic"
include(":convention")
