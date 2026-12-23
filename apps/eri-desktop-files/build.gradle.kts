// SPDX-License-Identifier: MPL-2.0
// ERI Files, the Mac app: Compose Desktop (JVM) around the shared screens (`FilesRoot` of :core:filesui) plus a "Folders on this
// Mac" screen that drives the `eri-sync` engine (docs/dev/eri-files-sync.md, "The Mac client contract").
//
// The shared modules are not Gradle dependencies: their commonMain sources are compiled into this module (`shared` below), so
// adding the Mac does not change a line of the Android/iOS build. What each of them needs from the platform (`expect` in
// commonMain) is in src/jvmMain/.../Platform.kt.
import org.jetbrains.compose.desktop.application.dsl.TargetFormat

plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

val core = "../brain-android/core"
val shared = listOf("model", "network", "store", "designsystem", "files", "filesui")

kotlin {
    jvmToolchain(17)
    jvm()
    sourceSets {
        commonMain {
            // one source tree for every shared module (their packages never clash: they are one app on the phones)
            kotlin.srcDirs(shared.map { "$core/$it/src/commonMain/kotlin" })
            dependencies {
                api(libs.kotlinx.serialization.json)
                implementation(libs.kotlinx.coroutines.core)
                api(libs.ktor.client.core)
                implementation(libs.ktor.client.content.negotiation)
                implementation(libs.ktor.client.websockets)
                implementation(libs.ktor.serialization.kotlinx.json)
                implementation(compose.runtime)
                implementation(compose.foundation)
                implementation(compose.material3)
                implementation(compose.ui)
                implementation(compose.components.resources)
                implementation(compose.components.uiToolingPreview)
                implementation(libs.cmp.icons.extended)
            }
        }
        jvmMain.dependencies {
            implementation(compose.desktop.currentOs)
            implementation("org.jetbrains.kotlinx:kotlinx-coroutines-swing:${libs.versions.coroutines.get()}")
            implementation(libs.ktor.client.okhttp)
            // the SQLite of the offline cache (the phones use the system one)
            implementation("androidx.sqlite:sqlite-bundled:${libs.versions.androidx.sqlite.get()}")
        }
        jvmTest.dependencies {
            implementation(kotlin("test"))
            @OptIn(org.jetbrains.compose.ExperimentalComposeLibrary::class)
            implementation(compose.uiTest)
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

// Never used to build: resolving it (gradle/verification/resolve-all.init.gradle) lists the native runtime of every machine the app is
// built or tested on in the dependency verification, whichever of them regenerates it.
val allDesktopOs by configurations.creating {
    isCanBeConsumed = false
    isCanBeResolved = true
}
dependencies {
    allDesktopOs(compose.desktop.macos_arm64)
    allDesktopOs(compose.desktop.linux_x64)
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.filesui.resources"
    publicResClass = true
    generateResClass = always
    customDirectory(
        sourceSetName = "commonMain",
        directoryProvider = provider { layout.projectDirectory.dir("$core/filesui/src/commonMain/composeResources") },
    )
}

compose.desktop {
    application {
        mainClass = "io.github.enricof64.eri.desktopfiles.MainKt"
        nativeDistributions {
            targetFormats(TargetFormat.Dmg)
            packageName = "ERI Files"
            packageVersion = "1.0.0" // macOS wants a first number above zero
            // the sync engine rides along: `resources/macos-arm64/eri-sync` (built by scripts/build-mac-app.sh, never committed)
            appResourcesRootDir.set(layout.projectDirectory.dir("resources"))
            macOS { bundleID = "io.github.enricof64.eri.files.desktop" }
        }
    }
}
