// :core:sync — what ERI Note and ERI Task share around their sync engines:
// the per-profile loop (SyncLoop: debounce, reachability, status), the
// WorkManager worker base and the two unique jobs (SyncSchedule). The engines
// themselves (what is pushed and pulled, how conflicts merge) stay in the apps.
plugins {
    alias(libs.plugins.brain.android.library)
}

android {
    namespace = "io.github.enricof64.eri.core.sync"
}

dependencies {
    api(project(":core:network"))
    api(libs.androidx.work.runtime.ktx)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
}
