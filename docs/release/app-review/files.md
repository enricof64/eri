[Review pack](README.md)

# ERI Files: review notes

**Platforms:** iOS and Android. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

Use the app's *Connect* screen (it has an address field and a token field, the same pair as the other apps; the address must start with `https://`): type `<DEMO_ADDRESS>` and paste the token `<REVIEW_TOKEN>`. The Files app also needs the **Files address** `<DEMO_FILES_ADDRESS>` if it asks for one (the demo has the Files server on its own address). **A demo with invented files is one tap away on the first screen** (*Try the demo*): it needs no server and shows the same screens; use it first if the server is not reachable.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Spaces**: two spaces appear (the person's own and *Family*). Open *Documents → Contracts*.
2. **Preview**: open the PNG photos and the Markdown and text documents; the receipts are small text files.
3. **Search**: search for `receipt`.
4. **Upload**: add a photo from the device to *Documents*; it appears in the list (removed by the nightly reset).
5. **Shared**: the *Shared* tab lists the folder shared with the person (when the demo has the sharing part, see the runbook).
6. **Trash**: delete the uploaded file, open the trash, restore it.
7. **Sign out / Leave the demo**: from the profile menu.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Camera (to scan into the space, optional), photo library (upload), notifications. No special hardware.

## What leaves the device

Files are sent to the Files address typed at sign-in (the demo Files host), nowhere else. The demo mode (*Try the demo*) holds invented files in the app and sends nothing.

## Sign out and delete

*Profile menu → Sign out* revokes the session; *Leave the demo* closes the demo. No account in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Files is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
