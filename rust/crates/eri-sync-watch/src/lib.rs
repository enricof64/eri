// SPDX-License-Identifier: MPL-2.0
//! A wake-up when something in a folder changes, from the file-event service of macOS (FSEvents).
//!
//! It is an ACCELERATOR, never the truth: the engine rescans the folder every pass and settles what it finds; a lost, merged
//! or late event costs one polling interval, never a file. So the contract here is deliberately small: "something below
//! `dir` changed (outside the sync's own area)" is one `()` on a channel; which path and what happened is not reported.
//!
//! Only macOS has an implementation (`watch` answers `Err` elsewhere and the caller polls). The `unsafe` is confined to
//! `mac.rs`: declarations of nine C functions of CoreServices/CoreFoundation/libdispatch and one callback.

use std::path::Path;
use std::sync::mpsc::Sender;

/// Keeps the subscription alive; dropping it stops the events.
pub struct Watcher {
    #[cfg(target_os = "macos")]
    _inner: mac::Stream,
    #[cfg(not(target_os = "macos"))]
    _inner: (),
}

/// Send `()` on `tx` (events are coalesced by the system for about a second) whenever something below `dir` changes,
/// except below its directory called `area` (the sync's own `.eri-sync`, which the engine writes all the time).
///
/// # Errors
/// A sentence when the platform has no file-event service or the stream could not be started.
pub fn watch(dir: &Path, area: &str, tx: Sender<()>) -> Result<Watcher, String> {
    #[cfg(target_os = "macos")]
    {
        Ok(Watcher {
            _inner: mac::Stream::start(dir, area, tx)?,
        })
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (dir, area, tx);
        Err("no file-event service on this platform: polling only".to_owned())
    }
}

/// True when this build can deliver events.
pub const fn available() -> bool {
    cfg!(target_os = "macos")
}

#[cfg(target_os = "macos")]
mod mac {
    use std::ffi::{CString, c_char, c_void};
    use std::path::Path;
    use std::ptr;
    use std::sync::mpsc::Sender;

    type CFAllocatorRef = *const c_void;
    type CFStringRef = *const c_void;
    type CFArrayRef = *const c_void;
    type FSEventStreamRef = *mut c_void;
    type DispatchQueue = *mut c_void;

    #[repr(C)]
    struct FSEventStreamContext {
        version: isize,
        info: *mut c_void,
        retain: Option<extern "C" fn(*const c_void) -> *const c_void>,
        release: Option<extern "C" fn(*const c_void)>,
        copy_description: Option<extern "C" fn(*const c_void) -> CFStringRef>,
    }

    type Callback = extern "C" fn(
        stream: FSEventStreamRef,
        info: *mut c_void,
        count: usize,
        paths: *mut *const c_char,
        flags: *const u32,
        ids: *const u64,
    );

    const UTF8: u32 = 0x0800_0100; // kCFStringEncodingUTF8
    const SINCE_NOW: u64 = u64::MAX; // kFSEventStreamEventIdSinceNow
    // kFSEventStreamCreateFlagNoDefer | kFSEventStreamCreateFlagFileEvents; no UseCFTypes: the paths arrive as C strings
    const FLAGS: u32 = 0x2 | 0x10;

    #[link(name = "CoreFoundation", kind = "framework")]
    unsafe extern "C" {
        static kCFTypeArrayCallBacks: c_void;
        fn CFStringCreateWithCString(
            alloc: CFAllocatorRef,
            c: *const c_char,
            enc: u32,
        ) -> CFStringRef;
        fn CFArrayCreate(
            alloc: CFAllocatorRef,
            values: *const *const c_void,
            n: isize,
            cb: *const c_void,
        ) -> CFArrayRef;
        fn CFRelease(o: *const c_void);
    }

    #[link(name = "CoreServices", kind = "framework")]
    unsafe extern "C" {
        fn FSEventStreamCreate(
            alloc: CFAllocatorRef,
            cb: Callback,
            ctx: *const FSEventStreamContext,
            paths: CFArrayRef,
            since: u64,
            latency: f64,
            flags: u32,
        ) -> FSEventStreamRef;
        fn FSEventStreamSetDispatchQueue(s: FSEventStreamRef, q: DispatchQueue);
        fn FSEventStreamStart(s: FSEventStreamRef) -> u8;
        fn FSEventStreamStop(s: FSEventStreamRef);
        fn FSEventStreamInvalidate(s: FSEventStreamRef);
        fn FSEventStreamRelease(s: FSEventStreamRef);
    }

    // libdispatch is part of libSystem, which every program links
    unsafe extern "C" {
        fn dispatch_queue_create(label: *const c_char, attr: *const c_void) -> DispatchQueue;
        fn dispatch_release(o: *mut c_void);
    }

    /// What the callback needs: where to send and what to ignore.
    struct Info {
        tx: Sender<()>,
        skip: Vec<u8>, // "/<area>" as bytes: a path with "/<area>/" or ending in "/<area>" is the engine's own
    }

    extern "C" fn on_events(
        _s: FSEventStreamRef,
        info: *mut c_void,
        count: usize,
        paths: *mut *const c_char,
        _flags: *const u32,
        _ids: *const u64,
    ) {
        // SAFETY: `info` is the `Info` boxed in `start` and kept alive until the stream is released (see `release_info`);
        // `paths` holds `count` NUL-terminated strings for the duration of this call.
        let (info, paths) = unsafe {
            (
                &*(info as *const Info),
                std::slice::from_raw_parts(paths.cast_const(), count),
            )
        };
        let real = paths.iter().any(|&p| {
            // SAFETY: each entry is a valid C string for the duration of the call
            let b = unsafe { std::ffi::CStr::from_ptr(p) }.to_bytes();
            !is_own(b, &info.skip)
        });
        if real {
            let _ = info.tx.send(()); // the receiver is gone: the watcher is being dropped
        }
    }

    /// Is `path` the sync's own area, or inside it?
    fn is_own(path: &[u8], skip: &[u8]) -> bool {
        if path.ends_with(skip) {
            return true;
        }
        path.windows(skip.len() + 1)
            .any(|w| w.starts_with(skip) && w[skip.len()] == b'/')
    }

    extern "C" fn release_info(info: *const c_void) {
        // SAFETY: called once by the system when the stream is released; the pointer came from `Box::into_raw` in `start`
        drop(unsafe { Box::from_raw(info as *mut Info) });
    }

    pub struct Stream {
        stream: FSEventStreamRef,
        queue: DispatchQueue,
    }

    // SAFETY: the stream is only touched from `start` and `drop`, one thread at a time (it is owned by `Watcher`); the
    // callbacks run on the system's queue and only use the `Sender` and the immutable skip list.
    unsafe impl Send for Stream {}

    impl Stream {
        pub fn start(dir: &Path, area: &str, tx: Sender<()>) -> Result<Stream, String> {
            let real = std::fs::canonicalize(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
            let c = CString::new(real.to_string_lossy().as_bytes())
                .map_err(|_| "a NUL in the path".to_owned())?;
            let info = Box::into_raw(Box::new(Info {
                tx,
                skip: format!("/{area}").into_bytes(),
            }));
            let ctx = FSEventStreamContext {
                version: 0,
                info: info.cast(),
                retain: None,
                release: Some(release_info),
                copy_description: None,
            };
            let label = c"io.github.enricof64.eri.sync.fsevents";
            // SAFETY: plain CoreFoundation/FSEvents calls with valid arguments; every object created here is released
            // on every path (the path string and array right after the stream copies them; the stream and queue in `drop`).
            unsafe {
                let s = CFStringCreateWithCString(ptr::null(), c.as_ptr(), UTF8);
                if s.is_null() {
                    drop(Box::from_raw(info));
                    return Err("CFStringCreateWithCString failed".into());
                }
                let arr = CFArrayCreate(
                    ptr::null(),
                    &raw const s,
                    1,
                    &raw const kCFTypeArrayCallBacks,
                );
                CFRelease(s);
                if arr.is_null() {
                    drop(Box::from_raw(info));
                    return Err("CFArrayCreate failed".into());
                }
                let stream = FSEventStreamCreate(
                    ptr::null(),
                    on_events,
                    &raw const ctx,
                    arr,
                    SINCE_NOW,
                    0.5,
                    FLAGS,
                );
                CFRelease(arr);
                if stream.is_null() {
                    drop(Box::from_raw(info));
                    return Err("FSEventStreamCreate failed".into());
                }
                let queue = dispatch_queue_create(label.as_ptr(), ptr::null());
                FSEventStreamSetDispatchQueue(stream, queue);
                if FSEventStreamStart(stream) == 0 {
                    FSEventStreamInvalidate(stream);
                    FSEventStreamRelease(stream); // frees `info` through `release_info`
                    dispatch_release(queue);
                    return Err("FSEventStreamStart failed".into());
                }
                Ok(Stream { stream, queue })
            }
        }
    }

    impl Drop for Stream {
        fn drop(&mut self) {
            // SAFETY: the stream and the queue were created by `start` and are released exactly once, here
            unsafe {
                FSEventStreamStop(self.stream);
                FSEventStreamInvalidate(self.stream);
                FSEventStreamRelease(self.stream);
                dispatch_release(self.queue);
            }
        }
    }

    #[cfg(test)]
    mod tests {
        use super::is_own;

        #[test]
        fn own_area_is_recognised_only_as_a_whole_component() {
            let skip = b"/.eri-sync";
            assert!(is_own(b"/r/.eri-sync", skip));
            assert!(is_own(b"/r/.eri-sync/state.sqlite-wal", skip));
            assert!(!is_own(b"/r/.eri-sync-notes/a.txt", skip));
            assert!(!is_own(b"/r/docs/a.txt", skip));
        }
    }
}
