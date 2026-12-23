// SPDX-License-Identifier: MPL-2.0
// :core:mail — ERI Mail on the phones (M4a, docs/dev/eri-mail-app.md): the client of the unified-inbox API (/v1/mail/inbox, /search,
// /conversations, /mailboxes/{m}/messages, /actions), the encrypted offline cache with its size setting, the outbox of archive / star /
// read, the on-device snooze, the controllers and a fake backend with invented data. No UI here (:core:mailui) and no platform code
// but the cache cipher (Android Keystore, iOS Keychain). The phone never talks to a mail provider: it syncs from the ERI server.
import org.jetbrains.kotlin.gradle.plugin.mpp.KotlinNativeTarget

plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    // The iOS test binaries link the SQLite driver of :core:store: the system SQLite, in every iOS SDK.
    targets.withType<KotlinNativeTarget>().configureEach {
        binaries.configureEach { linkerOpts("-lsqlite3") }
    }
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            api(project(":core:network"))
            api(project(":core:store"))
            api(libs.kotlinx.serialization.json)
            implementation(libs.kotlinx.coroutines.core)
        }
        getByName("androidUnitTest").dependencies {
            implementation(libs.robolectric)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.mail"
    testOptions.unitTests.isIncludeAndroidResources = true
}
