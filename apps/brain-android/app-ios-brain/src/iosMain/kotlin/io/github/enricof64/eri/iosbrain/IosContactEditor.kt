// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosbrain

import kotlinx.cinterop.ExperimentalForeignApi
import platform.Contacts.CNContact
import platform.Contacts.CNContactStore
import platform.Contacts.CNMutableContact
import platform.Contacts.predicateForContactsMatchingName
import platform.ContactsUI.CNContactViewController
import platform.UIKit.UIApplication
import platform.UIKit.UINavigationController
import platform.UIKit.UITabBarController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene

/**
 * «Edit name and numbers» of the person page on iOS: the phone's OWN contact screen (`CNContactViewController`), not an editor of ours.
 * With the Contacts permission already granted and exactly one contact of that name, that contact opens (editing allowed); otherwise a
 * new-contact screen opens with the name filled in and the person decides. Nothing here asks for the permission.
 *
 * UNVERIFIED: written without a Mac (the iOS targets are not compiled on the server). Check on a device: the sheet opens, Cancel and
 * Done close it, and the address book changes only when Done is tapped.
 */
object IosContactEditor {
    @OptIn(ExperimentalForeignApi::class)
    fun open(name: String) {
        val store = CNContactStore()
        val keys = listOf(CNContactViewController.descriptorForRequiredKeys())
        val hits = store.unifiedContactsMatchingPredicate(CNContact.predicateForContactsMatchingName(name), keys, null)
        val one = hits?.singleOrNull() as? CNContact
        val vc = if (one != null) CNContactViewController.viewControllerForContact(one)
        else CNContactViewController.viewControllerForNewContact(CNMutableContact().also { it.setGivenName(name) })
        vc.contactStore = store
        vc.allowsEditing = true
        topController()?.presentViewController(UINavigationController(rootViewController = vc), animated = true, completion = null)
    }

    private fun topController(): UIViewController? {
        val window: UIWindow? = UIApplication.sharedApplication.connectedScenes
            .filterIsInstance<UIWindowScene>().flatMap { it.windows.filterIsInstance<UIWindow>() }.firstOrNull { it.isKeyWindow() }
        var vc = window?.rootViewController
        while (true) {
            vc = when {
                vc?.presentedViewController != null -> vc.presentedViewController
                vc is UINavigationController -> vc.visibleViewController ?: return vc
                vc is UITabBarController -> vc.selectedViewController ?: return vc
                else -> return vc
            }
        }
    }
}
