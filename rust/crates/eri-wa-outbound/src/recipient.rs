// SPDX-License-Identifier: MPL-2.0
//! A recipient is a contact, resolved here, never a number somebody typed. A number that is not in the contact is refused, and a
//! group is refused whatever the contact says.

use eri_pim_core::phone::normalize_e164;
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Person,
    /// a group chat: refused in this version
    Group,
}

#[derive(Debug, Clone)]
pub struct Entry {
    pub kind: Kind,
    /// E.164
    pub phones: Vec<String>,
}

/// The contacts of one person, as the service reads them from the card store. Invented data in every test.
#[derive(Debug, Clone, Default)]
pub struct ContactBook {
    by_id: HashMap<i64, Entry>,
}

impl ContactBook {
    pub fn insert(&mut self, contact_id: i64, kind: Kind, raw_phones: &[&str], default_cc: &str) {
        let phones = raw_phones
            .iter()
            .filter_map(|p| normalize_e164(p, default_cc))
            .collect();
        self.by_id.insert(contact_id, Entry { kind, phones });
    }
    pub fn get(&self, contact_id: i64) -> Option<&Entry> {
        self.by_id.get(&contact_id)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecipientError {
    NotInContacts,
    IsGroup,
    NoNumber,
    /// the contact has several numbers and the request did not say which
    AmbiguousNumber,
    /// the number asked for is not one of the contact's
    NumberNotOfContact,
}

/// The number is private: it is never in `Debug`.
#[derive(Clone, PartialEq, Eq)]
pub struct Resolved {
    pub contact_id: i64,
    pub phone: String,
}

impl std::fmt::Debug for Resolved {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Resolved(contact={})", self.contact_id)
    }
}

impl Resolved {
    /// The last two digits, enough for a person to recognise which number the card is about.
    pub fn hint(&self) -> String {
        let n = self.phone.len();
        format!("…{}", &self.phone[n.saturating_sub(2)..])
    }
}

pub fn resolve(
    book: &ContactBook,
    contact_id: i64,
    phone: Option<&str>,
    default_cc: &str,
) -> Result<Resolved, RecipientError> {
    let e = book.get(contact_id).ok_or(RecipientError::NotInContacts)?;
    if e.kind == Kind::Group {
        return Err(RecipientError::IsGroup);
    }
    let chosen = match phone {
        Some(p) => {
            let n = normalize_e164(p, default_cc).ok_or(RecipientError::NumberNotOfContact)?;
            if !e.phones.contains(&n) {
                return Err(RecipientError::NumberNotOfContact);
            }
            n
        }
        None => match e.phones.as_slice() {
            [] => return Err(RecipientError::NoNumber),
            [one] => one.clone(),
            _ => return Err(RecipientError::AmbiguousNumber),
        },
    };
    Ok(Resolved {
        contact_id,
        phone: chosen,
    })
}
