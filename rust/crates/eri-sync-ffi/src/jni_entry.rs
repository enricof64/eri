// SPDX-License-Identifier: MPL-2.0
//! The JNI entry points of `io.github.enricof64.eri.archive.sync.NativeSync` (Kotlin `object` with `external fun`s). They only
//! pass strings to `pass_json` / `status_json`; a failure to read or build a Java string answers the error JSON, never panics.
//! Built with `--features jni` for the Android targets.

use jni::JNIEnv;
use jni::objects::{JClass, JString};
use jni::sys::{jint, jstring};

fn reply(env: &mut JNIEnv, text: &str) -> jstring {
    env.new_string(text)
        .map(|s| s.into_raw())
        .unwrap_or(std::ptr::null_mut())
}

fn read(env: &mut JNIEnv, s: &JString) -> Option<String> {
    env.get_string(s).ok().map(String::from)
}

const BAD: &str = r#"{"error":{"code":"bad_argument","message":"not a string"}}"#;

#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_enricof64_eri_archive_sync_NativeSync_abiVersion(
    _env: JNIEnv,
    _class: JClass,
) -> jint {
    crate::ABI_VERSION as jint
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_enricof64_eri_archive_sync_NativeSync_pass(
    mut env: JNIEnv,
    _class: JClass,
    config: JString,
) -> jstring {
    let text = match read(&mut env, &config) {
        Some(c) => crate::pass_json(&c),
        None => BAD.to_owned(),
    };
    reply(&mut env, &text)
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_enricof64_eri_archive_sync_NativeSync_status(
    mut env: JNIEnv,
    _class: JClass,
    dir: JString,
) -> jstring {
    let text = match read(&mut env, &dir) {
        Some(d) => crate::status_json(&d),
        None => BAD.to_owned(),
    };
    reply(&mut env, &text)
}
