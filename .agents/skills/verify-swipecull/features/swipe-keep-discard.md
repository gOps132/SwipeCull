# Swipe keep and discard

A user starts a culling session on a set of photos and decides each one: keep it, or discard it. Each decision moves the card to the next photo, updates the counters and freed space, and is saved to the database.

## Sub-features

- Start a new demo session with 4 photos and see the first card with empty counters.
- Keep with the Keep button; the card advances and "✓ 1 kept" updates.
- Discard with the ArrowLeft key; the card advances, "✗ 1 trashed" updates, space freed shows 3.4 MB, and "Review" becomes enabled.
- Keep by dragging the card 200px to the right.
- A 30px nudge does not count as a decision.
- No uncaught page errors or local 5xx responses during the session.

## How to get to it (user POV)

1. Open the home page at `/`.
2. Click the "+ New" button in the header (visible at 1280px wide).
3. In the New session dialog, leave the source as demo. Set the folder name and photo count to 4, then click Create.
4. The session page opens on IMG_0001.jpg with counters at zero.
5. Decide each card with Keep (Right arrow or the button) or Discard (Left arrow or the button), or drag it.

## Driving it with Playwright

Preconditions:
- Server is running (`verify.sh` does this) and the verify user exists.
- Chromium is installed for Playwright.

Steps (the driver's `swipe-keep-discard` journey does these):
- Create the session: `page.goto(BASE + '/')`, click `button[onclick="openNewSessionModal()"]`, fill `#new-folder-name` with a folder name and `#new-folder-count` with `4`, click `#new-session-submit`.
  - Observable: URL matches `/session/<id>/`, `#new-session-source` value is `demo`, `#img-name` is `IMG_0001.jpg`, `#keep-count-text` is `✓ 0 kept`, `#trash-count-text` is `✗ 0 trashed`, `#files-remaining` is `4`.
- Keep IMG_0001: click `#btn-keep`, wait for `POST .../decide/` with status 200.
  - Observable: `#img-name` becomes `IMG_0002.jpg`, `#keep-count-text` is `✓ 1 kept`, `#files-remaining` is `3`.
- Discard IMG_0002: press `ArrowLeft`, wait for the decide POST.
  - Observable: `#img-name` becomes `IMG_0003.jpg`, `#trash-count-text` is `✗ 1 trashed`, `#space-cleared` is `3.4 MB`, `#review-trash` is enabled.
- Drag keep: mouse down on `#triage-card`, move 200px right, mouse up. Wait for the decide POST.
  - Observable: `#img-name` becomes `IMG_0004.jpg`.
- Small nudge: drag 30px right and release. No decide POST should be sent.
  - Observable: `#img-name` stays `IMG_0004.jpg`.
- Database: read `swipe_decision` for this session.
  - Observable: IMG_0001 is `keep`, IMG_0002 is `trash`, IMG_0003 is `keep`, and there are 3 rows in total.
- Error check: no page errors and no local 5xx responses were recorded.

Screenshots are saved after each step as `swipe-keep-discard/*.png`.

## Gotchas

- The app ignores keyboard decisions while a card is animating (about 230ms). Wait for the next name before pressing the next key, or the key is dropped.
- The keyboard handler ignores keys while a `<dialog>` is open or focus is in an input or select. Keys pressed with the New session dialog still open do nothing.
- The `#tab-source-demo` button only renders when Google Drive is connected. Without Drive, the driver checks that `#new-session-source` is `demo` instead of clicking a tab.
- The drag threshold is 60px. A 30px move is a no-op by design.
- The template ships with `#files-remaining` set to 8 before the session data loads. Assert it after navigation to the session page, not on the bare template.
