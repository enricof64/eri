// SPDX-License-Identifier: MPL-2.0
// :core:devices — network scanners and printers for ERI Files (docs/dev/eri-files-scan-print.md): the device model, the saved-devices store,
// the LAN guard, an eSCL client (scanning over HTTP/XML), an IPP client (printer status and direct print), a JPEG header reader and the
// discovery interface (Android NsdManager in androidMain). Pure Kotlin on top of ktor; the screens are in :core:filesui.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:model"))
            api(libs.ktor.client.core)
            implementation(libs.kotlinx.coroutines.core)
            api(libs.kotlinx.serialization.json)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        androidMain.dependencies {
            implementation(libs.ktor.client.okhttp)
            implementation(libs.kotlinx.coroutines.android)
            implementation(libs.androidx.core.ktx)
        }
        iosMain.dependencies {
            implementation(libs.ktor.client.darwin)
        }
        getByName("androidUnitTest").dependencies {
            implementation(libs.ktor.client.okhttp)
        }
    }
}

android {
    namespace = "io.github.enricof64.eri.core.devices"
}
