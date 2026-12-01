// SPDX-License-Identifier: AGPL-3.0-only
// Convention plugins. AGP and KGP are `compileOnly`: at runtime they come from
// the root build classpath (declared there with `apply false`), so both live in
// the same classloader — see the comment in ../../build.gradle.kts.
plugins {
    `kotlin-dsl`
}

group = "io.github.enricof64.eri.buildlogic"

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    compileOnly(libs.android.gradlePlugin)
    compileOnly(libs.kotlin.gradlePlugin)
}

gradlePlugin {
    plugins {
        register("androidApplication") {
            id = "brain.android.application"
            implementationClass = "AndroidApplicationConventionPlugin"
        }
        register("androidLibrary") {
            id = "brain.android.library"
            implementationClass = "AndroidLibraryConventionPlugin"
        }
        register("kmpLibrary") {
            id = "brain.kmp.library"
            implementationClass = "KmpLibraryConventionPlugin"
        }
    }
}
