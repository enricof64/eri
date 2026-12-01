// SPDX-License-Identifier: AGPL-3.0-only
// :core:push — what every app's notifications share: the UnifiedPush
// registration per profile (PushRegistrar/PushController), the receiver base
// (AppPushService), channel/permission helpers and the «Nega» receiver base.
// The apps keep their own Service/Receiver subclasses (their manifests name
// them) and their own channels and notification content.
plugins {
    alias(libs.plugins.brain.android.library)
}

android {
    namespace = "io.github.enricof64.eri.core.push"
}

dependencies {
    api(project(":core:network"))
    api(libs.unifiedpush.connector)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.ktor.client.mock)
}
