// SPDX-License-Identifier: MPL-2.0
//! The Apple profile: well formed, the host from configuration, the token only where it must be, stable identifiers.
use eri_pim_server::profile::{ProfileError, Spec, render};

fn spec<'a>(base: &'a str, person: &'a str, name: &'a str, token: &'a str) -> Spec<'a> {
    Spec {
        base_url: base,
        person,
        display_name: name,
        token,
    }
}

#[test]
fn a_profile_has_one_card_account_and_one_calendar_account_for_the_person() {
    let p = render(&spec(
        "https://dav.example.test",
        "alice",
        "Home <ERI>",
        "erip_invented-token",
    ))
    .unwrap();
    // well formed (an independent XML parser reads it)
    let mut r = quick_xml::Reader::from_str(&p);
    let mut depth = 0i32;
    loop {
        match r.read_event() {
            Ok(quick_xml::events::Event::Eof) => break,
            Ok(quick_xml::events::Event::Start(_)) => depth += 1,
            Ok(quick_xml::events::Event::End(_)) => depth -= 1,
            Ok(_) => {}
            Err(e) => panic!("not XML: {e}"),
        }
    }
    assert_eq!(depth, 0);
    assert!(p.contains("com.apple.carddav.account") && p.contains("com.apple.caldav.account"));
    assert!(p.contains("<key>CardDAVPrincipalURL</key><string>/dav/principals/alice/</string>"));
    assert!(p.contains("<key>CalDAVHostName</key><string>dav.example.test</string>"));
    assert!(
        p.contains("<key>CalDAVPort</key><integer>443</integer>")
            && p.contains("<key>CalDAVUseSSL</key><true/>")
    );
    assert!(p.contains("Home &lt;ERI&gt;") && !p.contains("Home <ERI>"));
    assert!(p.contains("<key>PayloadRemovalDisallowed</key><false/>"));
    // the token appears in the two accounts and nowhere else
    assert_eq!(p.matches("erip_invented-token").count(), 2);
}

#[test]
fn the_same_inputs_give_the_same_identifiers_and_other_inputs_do_not() {
    let a = render(&spec("https://dav.example.test", "alice", "", "t1")).unwrap();
    let b = render(&spec("https://dav.example.test", "alice", "", "t2")).unwrap();
    let c = render(&spec("https://dav.example.test", "bob", "", "t1")).unwrap();
    let ids = |s: &str| {
        s.lines()
            .filter(|l| l.contains("PayloadUUID"))
            .map(String::from)
            .collect::<Vec<_>>()
    };
    assert_eq!(
        ids(&a),
        ids(&b),
        "a new token is a re-install of the same accounts, not a second set"
    );
    assert_ne!(ids(&a), ids(&c));
    assert!(ids(&a).iter().all(|l| l.matches('-').count() == 4));
    assert_eq!(ids(&a).len(), 3);
}

#[test]
fn the_host_comes_from_the_configuration_and_only_https_is_accepted() {
    let p = render(&spec("https://dav.example.test:8443/", "alice", "", "t")).unwrap();
    assert!(p.contains("<key>CardDAVPort</key><integer>8443</integer>"));
    for bad in [
        "http://dav.example.test",
        "dav.example.test",
        "https://",
        "https://dav.example.test/dav",
        "https://u:p@dav.example.test",
        "https://dav.example.test:notaport",
        "https://dav example.test",
    ] {
        assert_eq!(
            render(&spec(bad, "alice", "", "t")).unwrap_err(),
            ProfileError::BaseUrl,
            "{bad}"
        );
    }
    assert_eq!(
        render(&spec("https://dav.example.test", "../etc", "", "t")).unwrap_err(),
        ProfileError::Person
    );
    assert_eq!(
        render(&spec("https://dav.example.test", "alice", "", "  \n")).unwrap_err(),
        ProfileError::Token
    );
}
