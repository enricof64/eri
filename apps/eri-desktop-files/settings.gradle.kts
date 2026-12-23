// SPDX-License-Identifier: MPL-2.0
// ERI Files for the Mac (Compose Desktop). A build of its own: it takes the SHARED sources of apps/brain-android (the pure Kotlin
// of :core:files, the screens of :core:filesui, the theme) by path, so the Android and iOS builds and their dependency
// verification are not touched. Built and run on a Mac (docs/dev/eri-files-mac.md, section 14).
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
    // the same versions as the phone apps
    versionCatalogs {
        create("libs") { from(files("../brain-android/gradle/libs.versions.toml")) }
    }
}

rootProject.name = "eri-desktop-files"
