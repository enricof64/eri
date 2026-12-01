// SPDX-License-Identifier: AGPL-3.0-only
//! macOS side of Handoff and Spotlight (SPEC §766). NOT run in CI: type-checked, exercised by hand (checklist in the SPEC).

use objc2::rc::Retained;
use objc2::runtime::{AnyClass, AnyObject, Bool, Sel};
use objc2::{sel, AnyThread, MainThreadMarker};
use objc2_core_spotlight::{CSSearchableIndex, CSSearchableItem, CSSearchableItemAttributeSet};
use objc2_foundation::{NSArray, NSString, NSURL, NSUserActivity};
use std::cell::RefCell;
use std::ffi::{c_char, CString};

use crate::continuity::Entry;

thread_local! {
    static CURRENT: RefCell<Option<Retained<NSUserActivity>>> = const { RefCell::new(None) };
}

/// Main thread only. `None` stops advertising.
pub fn set_activity(url: Option<&str>, title: &str) {
    CURRENT.with(|c| {
        if let Some(old) = c.borrow_mut().take() {
            old.invalidate();
        }
        let Some(url) = url else { return };
        let Some(_mtm) = MainThreadMarker::new() else { return };
        let act = NSUserActivity::initWithActivityType(NSUserActivity::alloc(), &NSString::from_str("NSUserActivityTypeBrowsingWeb"));
        act.setTitle(Some(&NSString::from_str(title)));
        if let Some(u) = NSURL::URLWithString(&NSString::from_str(url)) {
            act.setWebpageURL(Some(&u));
        }
        act.setEligibleForHandoff(true);
        act.becomeCurrent();
        *c.borrow_mut() = Some(act);
    });
}

/// Replaces the whole index of this app (domain `eri.<product>`) with `entries`.
pub fn index(domain: &str, entries: &[Entry]) {
    let idx = unsafe { CSSearchableIndex::defaultSearchableIndex() };
    let items: Vec<Retained<CSSearchableItem>> = entries
        .iter()
        .map(|e| unsafe {
            #[allow(deprecated)]
            let attrs = CSSearchableItemAttributeSet::initWithItemContentType(CSSearchableItemAttributeSet::alloc(), &NSString::from_str("public.text"));
            attrs.setTitle(Some(&NSString::from_str(&e.title)));
            if !e.description.is_empty() {
                attrs.setContentDescription(Some(&NSString::from_str(&e.description)));
            }
            CSSearchableItem::initWithUniqueIdentifier_domainIdentifier_attributeSet(CSSearchableItem::alloc(), Some(&NSString::from_str(&e.unique_id)), Some(&NSString::from_str(domain)), &attrs)
        })
        .collect();
    unsafe {
        idx.deleteSearchableItemsWithDomainIdentifiers_completionHandler(&NSArray::from_retained_slice(&[NSString::from_str(domain)]), None);
        if !items.is_empty() {
            idx.indexSearchableItems_completionHandler(&NSArray::from_retained_slice(&items), None);
        }
    }
}

pub fn clear(domain: &str) {
    let idx = unsafe { CSSearchableIndex::defaultSearchableIndex() };
    unsafe { idx.deleteSearchableItemsWithDomainIdentifiers_completionHandler(&NSArray::from_retained_slice(&[NSString::from_str(domain)]), None) };
}

// ── a Spotlight result was chosen ───────────────────────────────────────────
// The windowing library's application delegate does not implement `application:continueUserActivity:restorationHandler:`, which is how the
// system hands a chosen Spotlight result to the app. The method is added to that delegate's class at run time (no swizzling: nothing is replaced;
// if a later library version adds its own, `class_addMethod` refuses and Spotlight results simply stop opening the app).

extern "C" fn continue_activity(_this: *mut AnyObject, _cmd: Sel, _app: *mut AnyObject, activity: *mut AnyObject, _handler: *mut AnyObject) -> Bool {
    // SAFETY: the system passes a live NSUserActivity.
    let act: &NSUserActivity = unsafe { &*(activity as *const NSUserActivity) };
    let ty = act.activityType().to_string();
    if ty != "com.apple.corespotlightitem" {
        return Bool::NO;
    }
    let Some(info) = act.userInfo() else { return Bool::NO };
    let key = NSString::from_str("kCSSearchableItemActivityIdentifier");
    let Some(val) = info.objectForKey(&key) else { return Bool::NO };
    // SAFETY: the value for this key is documented as an NSString.
    let s: Retained<NSString> = unsafe { Retained::cast_unchecked(val) };
    crate::continuity::on_spotlight(&s.to_string());
    Bool::YES
}

pub fn install_continue_handler(mtm: MainThreadMarker) {
    let app = objc2_app_kit::NSApplication::sharedApplication(mtm);
    let Some(delegate) = app.delegate() else { return };
    let obj: &AnyObject = unsafe { &*(Retained::as_ptr(&delegate) as *const AnyObject) };
    let cls: &AnyClass = obj.class();
    let types = CString::new("c@:@@@").unwrap();
    // SAFETY: the function matches the selector's signature (BOOL, id, SEL, id, id, id).
    let ok = unsafe {
        objc2::ffi::class_addMethod(
            cls as *const AnyClass as *mut _,
            sel!(application:continueUserActivity:restorationHandler:),
            std::mem::transmute::<extern "C" fn(*mut AnyObject, Sel, *mut AnyObject, *mut AnyObject, *mut AnyObject) -> Bool, unsafe extern "C-unwind" fn()>(continue_activity),
            types.as_ptr() as *const c_char,
        )
    };
    if !ok.as_bool() {
        eprintln!("spotlight: could not add the continue-activity handler");
    }
}
