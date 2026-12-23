// SPDX-License-Identifier: MPL-2.0
//! The transforms leave everything they do not name byte for byte, and are deterministic.
use eri_pim_import::bundle::Mapping;
use eri_pim_import::transform;

fn map() -> Mapping {
    Mapping::default()
}

#[test]
fn an_ordinary_card_and_event_are_stored_untouched() {
    let card = "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:u-1\r\nFN:Invented Person\r\nX-CUSTOM;TYPE=a:one\r\nitem1.TEL:+39 345 000 0000\r\nitem1.X-ABLabel:work\r\nEND:VCARD\r\n";
    let c = transform::card(card, &map(), "39").unwrap();
    assert!(!c.changed);
    assert_eq!(c.raw, card);
    let ev = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:e-1\r\nDTSTART:20261224T100000Z\r\nSUMMARY:A folded\r\n  summary line\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    let o = transform::object(ev).unwrap();
    assert!(!o.changed);
    assert_eq!(o.raw, ev);
}

#[test]
fn a_placeholder_photo_goes_and_the_rest_of_the_card_stays() {
    let card = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:u-2\r\nFN:Invented Person\r\nPHOTO;VALUE=uri:http://crm.example.test/avatars/default/a-\r\n very-long-folded-name.png\r\nNOTE:keep\r\nEND:VCARD\r\n";
    let c = transform::card(card, &map(), "39").unwrap();
    assert!(c.changed && !c.raw.contains("PHOTO") && !c.raw.contains("very-long"));
    assert_eq!(
        c.raw,
        "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:u-2\r\nFN:Invented Person\r\nNOTE:keep\r\nEND:VCARD\r\n"
    );
    assert_eq!(c.flags.photo_placeholder_dropped, 1);
    // a URI that is not a placeholder is kept (a phone ignores it) and counted
    let other = card.replace("avatars/default", "pics/real");
    let c = transform::card(&other, &map(), "39").unwrap();
    assert!(!c.changed && c.flags.photo_uri_kept == 1);
}

#[test]
fn hostile_and_unsupported_input_is_a_code_never_a_panic() {
    for bad in [
        "",
        "BEGIN:VCARD\r\nEND:VCARD\r\n",
        "BEGIN:VCARD\r\nVERSION:2.1\r\nFN:x\r\nEND:VCARD\r\n",
        "not a card",
        "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:\u{0}\r\nEND:VCARD\r\n",
    ] {
        assert!(transform::card(bad, &map(), "39").is_err(), "{bad:?}");
    }
    for bad in [
        "",
        "BEGIN:VCALENDAR\r\nVERSION:1.0\r\nEND:VCALENDAR\r\n",
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
    ] {
        assert!(transform::object(bad).is_err(), "{bad:?}");
    }
}

#[test]
fn a_birthday_is_injected_in_the_form_of_the_cards_version() {
    let v3 = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:a\r\nFN:A\r\nEND:VCARD\r\n";
    assert!(
        transform::inject_bday(v3, (Some(1985), 3, 14), false)
            .contains("BDAY:1985-03-14\r\nEND:VCARD")
    );
    let no_year = transform::inject_bday(v3, (None, 3, 14), false);
    assert_eq!(
        transform::card(&no_year, &map(), "39").unwrap().bday,
        Some((None, 3, 14))
    );
    let v4 = "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:a\r\nFN:A\r\nEND:VCARD\r\n";
    assert_eq!(
        transform::card(
            &transform::inject_bday(v4, (None, 3, 14), true),
            &map(),
            "39"
        )
        .unwrap()
        .bday,
        Some((None, 3, 14))
    );
}
