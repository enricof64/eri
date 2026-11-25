// :core:today — the «Oggi» view of ERI Brain for iOS (SPEC §230): the day from `GET /v1/agenda/widget`, the
// state holder (load, refresh, optimistic task tick) and the Compose Multiplatform screen. The pure rules
// (what is still to come, the counts, the date) are tested on the JVM. Android's own Today (androidApp) is
// NOT built on this module: it keeps its screen and view model unchanged.
plugins {
    alias(libs.plugins.brain.kmp.library)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    sourceSets {
        commonMain.dependencies {
            api(project(":core:network"))
            api(project(":core:designsystem"))
            implementation(libs.kotlinx.coroutines.core)
            implementation(compose.runtime)
            implementation(compose.foundation)
            implementation(compose.material3)
            implementation(compose.ui)
            implementation(compose.components.resources)
            implementation(libs.androidx.lifecycle.runtime.compose)
            implementation(libs.cmp.icons.extended)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
        }
    }
}

compose.resources {
    packageOfResClass = "io.github.enricof64.eri.today.resources"
    publicResClass = true
    generateResClass = always
}

android {
    namespace = "io.github.enricof64.eri.core.today"
}
