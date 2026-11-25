## 501. ERI Brain on iOS: News with images, feedback and the newsletter (2026-11-25, branch `feat/ios-news-full`)

§472 shipped News on iOS read only and without pictures. This brings the parts of Android's 856-line News screen that need no Android-only machinery. All of it is shared code in `:core:brainshell` (`commonMain`), so it compiles for iOS and is covered by `commonTest`.

### 501.1 Behaviour
- **Images.** A story with an `image_url` shows a thumbnail (64 dp, cropped) on its row; the first story of the list, when it has an image, is a wide 2:1 «Top story» card with title and summary, as Android's featured card. The image is fetched through the server (`GET /v1/news/image/{id}`, `SectionsApi.newsImage`, the phone never contacts the image's site), asynchronously, with the placeholder colour showing meanwhile. It is cropped down at once, as Android does: a 192 px square for a row (Android 160), a 640×320 crop for the top story; the full-size decode is dropped (`centreCrop`, drawn into a small `ImageBitmap`).
- **Cache.** `NewsImages` keeps at most 24 thumbnails and 4 wide crops (a small LRU, `Lru`), skips a download over 3 MB, and does not ask twice for an id that has no usable image; a network error is retried. It is **in memory for the session**: Android's per-file disk cache (`NewsThumbs`) needs a file store that `commonMain` does not have. The cache is keyed by the profile id (`NewsSection(backend, profileId)`), so a story id never shows another account's image after a profile switch.
- **Feedback.** Each story has a «⋯» menu: Open, Like, Don't like, Less like this (`POST /v1/news/items/{id}/feedback`, actions `up`, `down`, `less`; `read` as before). The list changes at once as on Android (`NewsRules.apply`: up ticks the story, down and less remove it); if the server refuses, the previous list comes back and a line says so. A short line under the sections confirms a feedback. Android's offline queue of pending actions is **not** ported: iOS sends at once and reverts on failure.
- **Newsletter.** The latest edition (`GET /v1/news/prefs`, `last_edition`: title and «Il punto» lines) is a card at the end of the list. Android's footer button opens the «ERI News» conversation in ERI Chat through `brain://chat/<id>`; ERI Chat on iOS has no link that opens a given conversation (`eri-chat://` knows only `new` and `voice`), so the card says where the full newsletter is instead of offering a dead button.
- Not ported on purpose: subtopic editing and the widget (settings are edited on the web, owner rule), the «Edizione … · ieri» date wording.

### 501.2 Code
`SectionsBackend.newsImage / newsFeedback / newsPrefs` (defaults for fakes; `RepositorySectionsBackend` calls `SectionsApi`), `NewsImages.kt` (`Lru`, `centreCrop`, `NewsImages`, `NewsImage`), `NewsSection.kt` (`NewsAction`, `NewsRules.hasImage / featured / apply / editionKey`, `FeaturedStory`, `StoryMenu`, `NewsletterCard`). Strings `news_*` in `values/` and `values-it/` of `:core:brainshell`.

`NewsAction` and `NewsRules.apply` duplicate Android's `NewsAction` / `NewsView.applyAction` (androidApp, on `NewsSnapshot` and `java.time`, not shareable as is); folding Android onto the shared rules is a follow-up.

### 501.3 Tests
`NewsRulesTest`: thumbnail only with an `image_url`, featured only with an image, feedback applied as Android, wire words, edition keys, LRU eviction, the centre crop.

### 501.4 Not verified
No JDK or Mac on the server: Kotlin compilation and the tests run in CI; the iOS build is the manual `ios-build` workflow. Not run on a simulator or device: image decoding on iOS (`decodeToImageBitmap`), peak memory while a large JPEG decodes before it is cropped, the look of the cards, the menu, and a real server with images and a newsletter (the fixture backend has no news).
