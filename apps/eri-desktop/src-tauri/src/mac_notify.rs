// SPDX-License-Identifier: AGPL-3.0-only
//! macOS system notifications through `UNUserNotificationCenter` (SPEC §761). NOT run in CI: type-checked and exercised by hand on a Mac.
//!
//! Two categories: `ERI_OPEN`, with an «Open» action, and (SPEC §792) `ERI_CHECKIN`, with «Yes» and «Snooze» that run without opening the app
//! (`notifier::on_action`). Clicking the banner or «Open» calls `notifier::on_open(id)`; the request identifier is
//! the archive row's id, so a removal (`remove`) targets exactly the rows that stopped being unread. The system asks for permission the
//! first time; if it is refused nothing is posted and the Dock badge still works.

use block2::RcBlock;
use objc2::rc::Retained;
use objc2::runtime::{Bool, ProtocolObject};
use objc2::{define_class, msg_send, AllocAnyThread};
use objc2_foundation::{NSArray, NSError, NSObject, NSObjectProtocol, NSSet, NSString};
use objc2_user_notifications::{
    UNAuthorizationOptions, UNMutableNotificationContent, UNNotification, UNNotificationAction, UNNotificationActionOptions,
    UNNotificationCategory, UNNotificationCategoryOptions, UNNotificationPresentationOptions, UNNotificationRequest,
    UNNotificationResponse, UNUserNotificationCenter, UNUserNotificationCenterDelegate,
};
use std::sync::OnceLock;
use tauri::AppHandle;

const CATEGORY: &str = "ERI_OPEN";
const CHECKIN_CATEGORY: &str = "ERI_CHECKIN";
const ACTION_OPEN: &str = "open";
const ACTION_YES: &str = "yes";
const ACTION_SNOOZE: &str = "snooze";

define_class!(
    #[unsafe(super(NSObject))]
    #[name = "EriNotificationDelegate"]
    struct Delegate;

    unsafe impl NSObjectProtocol for Delegate {}

    unsafe impl UNUserNotificationCenterDelegate for Delegate {
        // a notification that arrives while the app is active still shows (the notifier already skips the ones the person is looking at)
        #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
        fn will_present(
            &self,
            _center: &UNUserNotificationCenter,
            _n: &UNNotification,
            handler: &block2::DynBlock<dyn Fn(UNNotificationPresentationOptions)>,
        ) {
            handler.call((UNNotificationPresentationOptions::Banner | UNNotificationPresentationOptions::List | UNNotificationPresentationOptions::Sound,));
        }

        // click on the banner (default action) or on «Open»
        #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
        fn did_receive(&self, _center: &UNUserNotificationCenter, response: &UNNotificationResponse, handler: &block2::DynBlock<dyn Fn()>) {
            let id = unsafe { response.notification().request().identifier() }.to_string();
            let action = unsafe { response.actionIdentifier() }.to_string();
            // dismiss (the x) is not an open
            if action == ACTION_OPEN || action == "com.apple.UNNotificationDefaultActionIdentifier" {
                crate::notifier::on_open(&id);
            } else if action == ACTION_YES || action == ACTION_SNOOZE {
                crate::notifier::on_action(&id, &action);
            }
            handler.call(());
        }
    }
);

static DELEGATE: OnceLock<usize> = OnceLock::new();

/// Registers the delegate, the «Open» category and asks for permission. Call once from the main thread (`setup`).
pub fn setup(_app: &AppHandle) {
    if DELEGATE.get().is_some() {
        return;
    }
    let this = Delegate::alloc();
    let delegate: Retained<Delegate> = unsafe { msg_send![this, init] };
    let center = unsafe { UNUserNotificationCenter::currentNotificationCenter() };
    unsafe { center.setDelegate(Some(ProtocolObject::from_ref(&*delegate))) };
    // the center keeps only a weak reference: keep the object alive for the life of the process
    let _ = DELEGATE.set(Retained::into_raw(delegate) as usize);

    let open = unsafe {
        UNNotificationAction::actionWithIdentifier_title_options(
            &NSString::from_str(ACTION_OPEN),
            &NSString::from_str("Open"),
            UNNotificationActionOptions::Foreground,
        )
    };
    let category = unsafe {
        UNNotificationCategory::categoryWithIdentifier_actions_intentIdentifiers_options(
            &NSString::from_str(CATEGORY),
            &NSArray::from_retained_slice(&[open]),
            &NSArray::new(),
            UNNotificationCategoryOptions::empty(),
        )
    };
    let yes = unsafe {
        UNNotificationAction::actionWithIdentifier_title_options(
            &NSString::from_str(ACTION_YES),
            &NSString::from_str("Yes"),
            UNNotificationActionOptions::empty(),
        )
    };
    let snooze = unsafe {
        UNNotificationAction::actionWithIdentifier_title_options(
            &NSString::from_str(ACTION_SNOOZE),
            &NSString::from_str("Snooze 15 min"),
            UNNotificationActionOptions::empty(),
        )
    };
    let checkin = unsafe {
        UNNotificationCategory::categoryWithIdentifier_actions_intentIdentifiers_options(
            &NSString::from_str(CHECKIN_CATEGORY),
            &NSArray::from_retained_slice(&[yes, snooze]),
            &NSArray::new(),
            UNNotificationCategoryOptions::empty(),
        )
    };
    unsafe { center.setNotificationCategories(&NSSet::from_retained_slice(&[category, checkin])) };
    let done = RcBlock::new(|_granted: Bool, _err: *mut NSError| {});
    unsafe {
        center.requestAuthorizationWithOptions_completionHandler(
            UNAuthorizationOptions::Alert | UNAuthorizationOptions::Badge | UNAuthorizationOptions::Sound,
            &done,
        )
    };
}

/// Posts one notification now. The row's id is the request identifier: posting the same id again replaces it.
pub fn post(id: &str, title: &str, body: &str, checkin: bool) {
    let center = unsafe { UNUserNotificationCenter::currentNotificationCenter() };
    let content = unsafe { UNMutableNotificationContent::new() };
    unsafe {
        content.setTitle(&NSString::from_str(title));
        content.setBody(&NSString::from_str(body));
        content.setCategoryIdentifier(&NSString::from_str(if checkin { CHECKIN_CATEGORY } else { CATEGORY }));
    }
    let request = unsafe { UNNotificationRequest::requestWithIdentifier_content_trigger(&NSString::from_str(id), &content, None) };
    let done = RcBlock::new(|_err: *mut NSError| {});
    unsafe { center.addNotificationRequest_withCompletionHandler(&request, Some(&done)) };
}

/// Takes these rows' notifications out of the notification centre (and any still pending): «read means gone».
pub fn remove(ids: &[String]) {
    if ids.is_empty() {
        return;
    }
    let center = unsafe { UNUserNotificationCenter::currentNotificationCenter() };
    let ns: Vec<Retained<NSString>> = ids.iter().map(|i| NSString::from_str(i)).collect();
    let arr = NSArray::from_retained_slice(&ns);
    unsafe {
        center.removeDeliveredNotificationsWithIdentifiers(&arr);
        center.removePendingNotificationRequestsWithIdentifiers(&arr);
    }
}
