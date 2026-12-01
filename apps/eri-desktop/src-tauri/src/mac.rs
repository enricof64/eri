// SPDX-License-Identifier: AGPL-3.0-only
//! macOS-only parts of the quick chat, SPEC §518. NOT run by the authors on a Mac before this change: every function here
//! is type-checked (`cargo check --target aarch64-apple-darwin`) and listed in the SPEC's manual checklist.
//!
//! - `float_over_fullscreen`: the window joins every Space and may sit next to a full-screen app.
//! - `front_app` / `selected_text`: context for the pill, read only when the person turned it on. The app's name needs no
//!   permission; the selected text goes through the Accessibility API and needs the app to be listed under
//!   System Settings > Privacy & Security > Accessibility (`accessibility_trusted`, `request_accessibility`).

use objc2::rc::Retained;
use objc2_app_kit::{NSRunningApplication, NSWindow, NSWindowCollectionBehavior, NSWorkspace};
use objc2_foundation::NSString;
use std::ffi::c_void;

/// kCGStatusWindowLevel: above normal windows, the level menu-bar extras use.
const STATUS_WINDOW_LEVEL: isize = 25;

/// Must run on the main thread (the caller uses `run_on_main_thread`).
pub fn float_over_fullscreen(window: &tauri::WebviewWindow) {
    let Ok(ptr) = window.ns_window() else { return };
    if ptr.is_null() {
        return;
    }
    // SAFETY: Tauri hands out the NSWindow of this live window; we only call setters, on the main thread.
    let win: &NSWindow = unsafe { &*(ptr as *const NSWindow) };
    win.setCollectionBehavior(
        NSWindowCollectionBehavior::CanJoinAllSpaces
            | NSWindowCollectionBehavior::FullScreenAuxiliary
            | NSWindowCollectionBehavior::IgnoresCycle,
    );
    win.setLevel(STATUS_WINDOW_LEVEL);
    win.setHidesOnDeactivate(false);
}

#[link(name = "ApplicationServices", kind = "framework")]
extern "C" {
    fn AXIsProcessTrusted() -> bool;
    fn AXIsProcessTrustedWithOptions(options: *const c_void) -> bool;
    fn AXUIElementCreateSystemWide() -> *mut c_void;
    fn AXUIElementCopyAttributeValue(element: *const c_void, attribute: *const c_void, value: *mut *mut c_void) -> i32;
    fn AXUIElementSetMessagingTimeout(element: *const c_void, seconds: f32) -> i32;
    static kAXTrustedCheckOptionPrompt: *const c_void;
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: *const c_void);
    fn CFDictionaryCreate(
        allocator: *const c_void,
        keys: *const *const c_void,
        values: *const *const c_void,
        count: isize,
        key_callbacks: *const c_void,
        value_callbacks: *const c_void,
    ) -> *const c_void;
    static kCFBooleanTrue: *const c_void;
    static kCFTypeDictionaryKeyCallBacks: [u8; 0];
    static kCFTypeDictionaryValueCallBacks: [u8; 0];
}

pub fn accessibility_trusted() -> bool {
    // SAFETY: plain C call, no arguments.
    unsafe { AXIsProcessTrusted() }
}

/// Asks macOS to show its own «wants to control this computer» dialog (and adds the app to the Accessibility list).
/// Returns whether the app is already trusted. The grant cannot be given from here: the person does it in System Settings.
pub fn request_accessibility() -> bool {
    // SAFETY: the dictionary is built from CoreFoundation constants and released after the call.
    unsafe {
        let keys = [kAXTrustedCheckOptionPrompt];
        let values = [kCFBooleanTrue];
        let dict = CFDictionaryCreate(
            std::ptr::null(),
            keys.as_ptr(),
            values.as_ptr(),
            1,
            kCFTypeDictionaryKeyCallBacks.as_ptr() as *const c_void,
            kCFTypeDictionaryValueCallBacks.as_ptr() as *const c_void,
        );
        let trusted = AXIsProcessTrustedWithOptions(dict);
        if !dict.is_null() {
            CFRelease(dict);
        }
        trusted
    }
}

/// Name and bundle identifier of the frontmost application, unless that is this app.
pub fn front_app() -> Option<(String, String)> {
    let app: Retained<NSRunningApplication> = NSWorkspace::sharedWorkspace().frontmostApplication()?;
    if app.processIdentifier() as u32 == std::process::id() {
        return None;
    }
    let name = app.localizedName().map(|s| s.to_string()).unwrap_or_default();
    let bundle = app.bundleIdentifier().map(|s| s.to_string()).unwrap_or_default();
    if name.is_empty() && bundle.is_empty() {
        return None;
    }
    Some((name, bundle))
}

fn ax_attr(element: *const c_void, name: &str) -> Option<*mut c_void> {
    let key = NSString::from_str(name);
    let mut out: *mut c_void = std::ptr::null_mut();
    // SAFETY: `key` is an NSString (toll-free bridged to CFString) alive for the call; `out` is written by the callee.
    let err = unsafe { AXUIElementCopyAttributeValue(element, &*key as *const NSString as *const c_void, &mut out) };
    if err == 0 && !out.is_null() {
        Some(out)
    } else {
        None
    }
}

fn ax_string(element: *const c_void, name: &str) -> Option<String> {
    let v = ax_attr(element, name)?;
    // SAFETY: AXSelectedText and AXSubrole are CFStrings; the copied value is ours to release.
    let s = unsafe { (*(v as *const NSString)).to_string() };
    unsafe { CFRelease(v) };
    Some(s)
}

/// The text selected in the focused element of the frontmost app, via Accessibility. None when the app is not trusted,
/// nothing is selected, the field is a password field, or the app does not expose the attribute (some apps, Electron
/// ones among them, do not). Never logged.
pub fn selected_text() -> Option<String> {
    if !accessibility_trusted() {
        return None;
    }
    // SAFETY: system-wide element is released below; every attribute copy is released by `ax_string`.
    unsafe {
        let sys = AXUIElementCreateSystemWide();
        if sys.is_null() {
            return None;
        }
        AXUIElementSetMessagingTimeout(sys, 0.4);
        let mut out = None;
        if let Some(focused) = ax_attr(sys, "AXFocusedUIElement") {
            let secure = ax_string(focused, "AXSubrole").map(|r| r == "AXSecureTextField").unwrap_or(false);
            if !secure {
                out = ax_string(focused, "AXSelectedText");
            }
            CFRelease(focused);
        }
        CFRelease(sys);
        out
    }
}

// ── lock and idle (computer use, phase 3b) ──────────────────────────────────

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGSessionCopyCurrentDictionary() -> *const c_void;
    fn CGEventSourceSecondsSinceLastEventType(state: i32, event_type: u32) -> f64;
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFDictionaryGetValue(dict: *const c_void, key: *const c_void) -> *const c_void;
    fn CFStringCreateWithCString(alloc: *const c_void, s: *const std::os::raw::c_char, encoding: u32) -> *const c_void;
    fn CFBooleanGetValue(b: *const c_void) -> u8;
}

/// Is the screen locked, or is this user's session not the one on the console (fast user switching)? NOT run on a locked Mac by the authors.
pub fn screen_locked() -> bool {
    // SAFETY: CoreGraphics/CoreFoundation calls with valid arguments; every object we create or copy is released.
    unsafe {
        let dict = CGSessionCopyCurrentDictionary();
        if dict.is_null() {
            return true; // no console session for this user
        }
        let key = CFStringCreateWithCString(std::ptr::null(), b"CGSSessionScreenIsLocked\0".as_ptr().cast(), 0x0800_0100);
        let locked = if key.is_null() {
            false
        } else {
            let v = CFDictionaryGetValue(dict, key);
            let l = !v.is_null() && CFBooleanGetValue(v) != 0;
            CFRelease(key);
            l
        };
        CFRelease(dict);
        locked
    }
}

/// Seconds since the last keyboard or mouse event of this session.
pub fn idle_seconds() -> Option<u64> {
    // SAFETY: plain call; state 0 = combined session, 0xFFFFFFFF = any input event type.
    let s = unsafe { CGEventSourceSecondsSinceLastEventType(0, u32::MAX) };
    (s.is_finite() && s >= 0.0).then_some(s as u64)
}
