# Delete and commit (finalize)

A user reviews the discarded photos before deleting them. Cancel leaves everything unchanged. Confirm deletes the discarded photos, shows a toast with the count, and updates the session. When the last photo is decided, the session shows "Session Complete" and is marked completed.

## Sub-features

- Discard IMG_0001 and IMG_0002, keep IMG_0003.
- Review opens a dialog that says 2 files. Cancel leaves the session unchanged: 4 photos, 3 decisions.
- Confirm deletes the 2 discarded photos. The toast says "Cleanup complete: 2 files removed.", and the database keeps IMG_0003 and IMG_0004.
- Keeping the last photo shows "Session Complete" and marks the session completed.
- No uncaught page errors or local 5xx responses during the session.

## How to get to it (user POV)

1. From the home page, click "+ New", leave the source as demo, set 4 photos, and click Create.
2. Press Left arrow twice to discard IMG_0001 and IMG_0002. Click Keep on IMG_0003.
3. Click Review. The finalize dialog says it will remove 2 files.
4. Click Cancel. The dialog closes and the session is unchanged.
5. Click Review again, then Confirm. The toast says 2 files were removed, and the session continues with IMG_0004.
6. Click Keep on IMG_0004. The card area shows "Session Complete".

## Driving it with Playwright

Preconditions:
- Server is running and the verify user exists.
- Chromium is installed for Playwright.

Steps (the driver's `delete-commit` journey does these):
- Create a 4-photo demo session as in [swipe-keep-discard](swipe-keep-discard.md).
- Discard IMG_0001 and IMG_0002: press `ArrowLeft` twice, waiting for the decide POST and the next name each time.
  - Observable: `#img-name` is `IMG_0003.jpg`, `#trash-count-text` is `✗ 2 trashed`.
- Keep IMG_0003: click `#btn-keep`, wait for the decide POST.
  - Observable: `#img-name` is `IMG_0004.jpg`, `#review-trash` is enabled.
- Open review: click `#review-trash`.
  - Observable: `#finalize-modal` is open, `#modal-trash-count` reads `2 files`.
- Cancel: click `#finalize-modal button[onclick="closeModal()"]`.
  - Observable: the dialog is closed. Database: 4 `media_file` rows and 3 `swipe_decision` rows for the session.
- Confirm: reopen review, click `#finalize-confirm-btn`, wait for `POST .../finalize/` with status 200.
  - Observable: the response has `deleted_count` 2 and `remaining` 2. The toast text is `Cleanup complete: 2 files removed.`. `total_files` is 2 in the database.
  - Database: `media_file` rows are IMG_0003 and IMG_0004 only.
- Complete: click `#btn-keep` on IMG_0004.
  - Observable: `#card-wrapper` contains "Session Complete", `#triage-card` count is 0, `cull_session.status` is `completed`.
- Error check: no page errors and no local 5xx responses were recorded.

Screenshots are saved after each step as `delete-commit/*.png`.

## Gotchas

- The demo path deletes local rows only. It does not call Google Drive, so the toast uses the local wording. The "moved to Google Drive Trash" wording only appears for Drive sessions, which this skill does not cover.
- Finalize deletes `MediaFile` rows, not the decision rows. Decisions stay in `swipe_decision`, which is why the driver checks `media_file` for the removed photos.
- Cancel must not send any POST. If the finalize POST appears after Cancel, that is a failure.
- Read `#modal-trash-count` after clicking Review. The count is only checked in the dialog, not on the page behind it.
- Session completion depends on the remaining count reaching zero. Keeping IMG_0004 is the last decision, which is why the driver makes it.
