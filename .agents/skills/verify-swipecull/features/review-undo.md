# Review and undo

A user who makes a wrong decision can undo it. Undo brings back the previous photo and deletes that photo's decision, and the counters follow. The Ctrl+Z (or Cmd+Z) key does the same from the keyboard, and Undo is disabled once there is nothing left to undo.

## Sub-features

- Keep IMG_0001 and discard IMG_0002 with the keyboard.
- The Undo button restores IMG_0002 as the current card and deletes its decision row.
- Ctrl+Z undoes the keep on IMG_0001, resets the counters to zero, and disables Undo when history is empty.
- No uncaught page errors or local 5xx responses during the session.

## How to get to it (user POV)

1. From the home page, click "+ New", leave the source as demo, set 4 photos, and click Create.
2. Click Keep on IMG_0001. The card moves to IMG_0002.
3. Press Left arrow to discard IMG_0002. The card moves to IMG_0003.
4. Click Undo (the button under the card, enabled after the first decision). IMG_0002 returns as the current card.
5. Press Ctrl+Z (Cmd+Z on macOS). IMG_0001 returns, and the counters go back to zero.

## Driving it with Playwright

Preconditions:
- Server is running and the verify user exists.
- Chromium is installed for Playwright.

Steps (the driver's `review-undo` journey does these):
- Create a 4-photo demo session as in [swipe-keep-discard](swipe-keep-discard.md).
  - Observable: `#img-name` is `IMG_0001.jpg`, `#btn-undo` is disabled.
- Keep IMG_0001: click `#btn-keep`, wait for the decide POST.
  - Observable: `#img-name` is `IMG_0002.jpg`, `#keep-count-text` is `✓ 1 kept`.
- Discard IMG_0002: press `ArrowLeft`, wait for the decide POST.
  - Observable: `#img-name` is `IMG_0003.jpg`, `#trash-count-text` is `✗ 1 trashed`, `#btn-undo` is enabled.
- Undo: click `#btn-undo`, wait for the undo POST `.../undo/` with status 200.
  - Observable: `#img-name` is `IMG_0002.jpg`, `#trash-count-text` is `✗ 0 trashed`, `#keep-count-text` is `✓ 1 kept`.
  - Database: `swipe_decision` has only the keep row for IMG_0001.
- Ctrl+Z: press `Control+z`, wait for the undo POST.
  - Observable: `#img-name` is `IMG_0001.jpg`, `#keep-count-text` is `✓ 0 kept`, `#trash-count-text` is `✗ 0 trashed`, `#files-remaining` is `4`, `#btn-undo` is disabled.
  - Database: `swipe_decision` is empty for this session.
- Error check: no page errors and no local 5xx responses were recorded.

Screenshots are saved after each step as `review-undo/*.png`.

## Gotchas

- The driver presses `Control+z`. The keyboard handler accepts Ctrl or Meta (Cmd), so a real Mac user with Cmd+Z reaches the same code path; the skill itself only sends Control+z.
- Undo deletes only the most recent decision. Two undos in a row are needed to clear two decisions.
- After the last undo, `#btn-undo` is disabled. Check the counters as well as the button, since the counters are what the user reads.
- The first decision must finish animating before the next keypress. Wait for the next name, as in the swipe journey.
