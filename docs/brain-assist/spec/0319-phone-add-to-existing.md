## 319. ERI Telefono: add a number to an existing contact (2026-11-17, branch `phone-add-to-existing`)

Stacked on SPEC 318 (PR for «Save in»).

### 319.1 Contract

- «Add to existing contact» next to «Add to contacts» for a number not in the address book: Recenti long-press menu,
  Keypad chip, the unknown-number Scheda. It opens a picker (search by name or number, rows with the photo).
- Picking a contact opens the editor on THAT contact with the number appended as a new phone row (mobile, editable);
  Save updates it in place (`ContactDiff.plan` against the loaded draft is exactly one insert: all other data kept,
  never a duplicate contact). A number the contact already has is not added twice.
- The raw contact written is the contact's first one that is not read-only and not WhatsApp's; the editor shows its account.
- The contact Scheda has «Add number»: the same editor with an empty mobile row.
- Not done: no separate «which raw contact» chooser for multi-account contacts.

### 319.2 Tests and what is verified

Unit tests (`Round3Test`): one insert only, duplicate number skipped, picker search. Previews added
(`ContactPickerPreview`). NOT verified: the real phone.
