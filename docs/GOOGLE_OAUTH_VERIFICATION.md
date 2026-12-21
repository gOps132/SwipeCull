# SwipeCull: Google OAuth Verification Prep

- **Audit date / source retrieval date:** 2026-12-21 (all Google URLs below were read on this date)
- **Baseline commit:** `8350a99`
- Companion document: [`DEPLOY_READINESS.md`](DEPLOY_READINESS.md)

## TL;DR

1. **SwipeCull requests exactly one Google scope today:** `https://www.googleapis.com/auth/drive`
   (`config/settings.py:149-151`). Google classifies it as **restricted**. Because SwipeCull stores Drive-derived data and
   tokens on its server, a **CASA security assessment** (annual) is required to leave "Testing"/unverified limits.
2. **Google Sign-In is not implemented.** No code requests `openid`/`email`/`profile` (see section 2). There is nothing to verify
   for sign-in until it is built.
3. **Can `drive.file` + Picker avoid the restricted scope?** `drive.file` is **non-sensitive** per Google, so it would avoid
   restricted-scope verification and CASA. But it grants *per-file* access to files the user picks or the app creates. It
   would break SwipeCull's current "browse any folder, import all photos in it, move to any folder" design unless the user
   picks the individual photos. **Whether picking a folder grants access to its children is not documented on any page I could read;
   it must be tested** (section 4). Recommended path: spike Option A, fall back to Option B only if the spike fails.
4. Verification cannot start until the app has a real domain, a homepage, a privacy policy and terms pages (none exist in the
   repo today) and Search Console domain verification. Those are owner-only actions (section 8).

---

## 1. What the code requests today (every scope, endpoint and Drive call)

### 1.1 OAuth flow

| Item | Value | Where |
| :-- | :-- | :-- |
| Scope list | `['https://www.googleapis.com/auth/drive']` (only scope) | `config/settings.py:149-151`; fallback default repeated at `apps/home/drive_service.py:44` |
| Auth endpoint | `https://accounts.google.com/o/oauth2/v2/auth` | `apps/home/drive_service.py:12` |
| Token endpoint | `https://oauth2.googleapis.com/token` | `apps/home/drive_service.py:13` |
| Auth params | `response_type=code`, `access_type=offline`, `prompt=consent`, random `state` | `apps/home/drive_service.py:40-48`; state stored in session `views.py:590-591`, verified `views.py:604-608` |
| Redirect URI | `GOOGLE_REDIRECT_URI` env, else `/drive/callback/` built from the request | `apps/home/views.py:575-577` |
| Code exchange | server-side with `client_secret` | `apps/home/drive_service.py:52-67` |
| Refresh | `grant_type=refresh_token` when expiry is within 60 s | `apps/home/drive_service.py:70-103` |
| Token storage | plaintext `TextField`s `access_token`, `refresh_token`, `token_expiry` | `apps/home/models.py:17-19`; saved at `views.py:627-636` |
| Disconnect | blanks tokens locally, sets `is_active=False`; **no call to Google's revoke endpoint** | `apps/home/views.py:641-652` |
| PKCE / `include_granted_scopes` | not used | `drive_service.py:40-48` |
| `openid`/`email`/`profile`, userinfo, ID token | **not requested or used anywhere** | `grep -rniE "openid|userinfo|id_token" apps config` returns nothing |

### 1.2 Drive API calls (all against `https://www.googleapis.com/drive/v3/files`, `drive_service.py:14`)

| Feature | HTTP call | Code | View caller |
| :-- | :-- | :-- | :-- |
| List all folders (picker modal) | `GET files?q=mimeType=folder and trashed=false` | `drive_service.py:111-130` | `views.py:832` |
| Browse a folder's subfolders/images | `GET files?q='<id>' in parents ...` | `drive_service.py:140-164` | `views.py:747`, `:800` |
| Page photos of a folder (import) | `GET files?...fields=...imageMediaMetadata,thumbnailLink` | `drive_service.py:195-216` | `views.py:750` |
| Sync folder at session create | `GET files?q='<id>' in parents and mimeType contains 'image/'` | `drive_service.py:219-261` | `views.py:210` |
| Thumbnail metadata refresh | `GET files/{id}?fields=thumbnailLink` | `drive_service.py:303-318` | via `views.py:899` |
| Fetch thumbnail bytes | `GET <thumbnailLink>` (Google content host), then with bearer token | `drive_service.py:286-300` | via `views.py:899` |
| Download full image | `GET files/{id}?alt=media` | `drive_service.py:340-350` | `views.py:899` (`drive_file_preview`) |
| Trash a file | `PATCH files/{id}` body `{"trashed": true}` | `drive_service.py:353-367` | `views.py:385` |
| Create folder | `POST files` (`mimeType` folder, `parents`) | `drive_service.py:370-392` | `views.py:862` |
| Move file | `GET files/{id}?fields=parents` then `PATCH files/{id}?addParents&removeParents` | `drive_service.py:395-428` | `views.py:383` |
| Permanent delete | **not used**: no `DELETE` and no `emptyTrash` call exists | `grep -n "requests.delete" apps` returns nothing | n/a |

Required capabilities, in plain terms: read metadata and content of the user's photos in **arbitrary** folders,
list the user's whole folder tree, create folders, modify parents (move), set `trashed`.

## 2. Google Sign-In status

- The login page button is `disabled` with "(Coming soon)" (`templates/login/login.html:75-81`). The register page
  button has no form or handler (`templates/register/register.html:76-79`).
- Authentication is Django username/password (`apps/login/views.py`, `apps/register/views.py`).
  `django-allauth` is in `requirements.txt:4` but not in `INSTALLED_APPS` and unused.
- **Therefore:** no sign-in scopes are requested today, and "Google Sign-In verification" is currently a no-op. If it is
  built later (OpenID Connect with `openid email profile`), see section 6.

## 3. Scope classification (official)

Source: Drive API scope guide, https://developers.google.com/workspace/drive/api/guides/api-specific-auth (retrieved 2026-12-21).

| Scope | Google's classification | Used by SwipeCull today |
| :-- | :-- | :-- |
| `https://www.googleapis.com/auth/drive` | **Restricted** | **Yes** (only scope) |
| `.../auth/drive.readonly` | Restricted | No |
| `.../auth/drive.metadata`, `drive.metadata.readonly` | Restricted | No |
| `.../auth/drive.file` | **Non-sensitive** | No |
| `.../auth/drive.appdata`, `drive.install` | Non-sensitive | No |
| `.../auth/drive.apps.readonly` | Sensitive | No |

Key official statements (page quoted/paraphrased from the Drive scope guide):
- "Whenever possible, use non-sensitive scopes as they grant per-file access."
- "If you store restricted scope data on servers (or transmit), then you must go through a security assessment."
- "If your Drive app uses restricted scopes, we recommend migrating to a non-sensitive Drive API scope."
- `drive.file` is described as for files "that you open with an app or that the user shares with an app while using the Google Picker API or the app's file picker."

`openid`, `email`, `profile`: the generic scopes page (https://developers.google.com/identity/protocols/oauth2/scopes) lists them with descriptions only.
The fetch of that page was truncated, so **I could not directly confirm any sensitivity label for these three scopes from it**.
What is documented (https://developers.google.com/identity/protocols/oauth2#expiration): apps in Testing status that request only
`openid`, `userinfo.email`, `userinfo.profile` are exempt from the 7-day refresh-token expiry, which is Google's own special case for basic sign-in scopes.
The widely understood position is that these three are non-sensitive and need only brand verification; treat that as **unverified from the pages I could read**
and confirm in the Cloud Console (the console labels sensitive/restricted scopes automatically, per https://support.google.com/cloud/answer/13463073).

## 4. The decisive question: `drive.file` + Google Picker vs SwipeCull's features

### 4.1 What is documented

- `drive.file` is non-sensitive (Drive scope guide above). Restricted-scope verification and CASA apply to `drive`, `drive.readonly`, `drive.metadata*`, not to `drive.file`.
- Picker works with `drive.file`: for web apps the Picker overview says scopes are flexible (`drive.file`, `drive.readonly`, etc.)
  (https://developers.google.com/workspace/drive/picker/guides/overview, retrieved 2026-12-21).
- Picker setup (https://developers.google.com/workspace/drive/picker/guides/web-picker): enable the **Google Picker API** in the Cloud project, create an API key (builder takes a developer key),
  pass an OAuth access token, and `setAppId` with the Cloud project number. Multi-select exists (`Feature.MULTISELECT_ENABLED`) and folders can be made selectable
  (`DocsView.setSelectFolderEnabled`), per the Picker reference pages.
- The same Picker guide states it "doesn't allow users to organize, move, or copy files"; file management must use the Drive API or Drive UI.

### 4.2 What is NOT documented (could not be verified)

None of the pages I read say:
- whether selecting a **folder** in Picker under `drive.file` gives the app access to that folder's children;
- whether a `drive.file` app can **list** files the user did not individually pick;
- whether it can **trash or move** picked files owned by the user, or re-parent them into a folder it was not granted.

The Drive scope guide describes `drive.file` only at the per-file level ("create new Drive files, or modify existing files, that you open with an app or that the user shares with an app").
Engineers commonly report that a picked folder does not expose its children under `drive.file`, but **that is community knowledge, not something I verified in Google documentation.**
Treat it as an open question and answer it with a half-day spike (section 4.4) before committing.

### 4.3 Feature-by-feature impact (assuming `drive.file` is strictly per-file)

| SwipeCull feature | Today (`drive`) | With `drive.file` + Picker |
| :-- | :-- | :-- |
| Browse folder tree (`list_drive_folders`, `list_drive_children`) | Works anywhere | **Lost** as built. Replace with Picker UI. |
| Import all photos in a folder | One click (`sync_folder_files`) | Only if folder pick exposes children (untested); otherwise the user multi-selects photos in Picker (Picker supports multi-select) |
| Read thumbnails/full images | Yes | Yes for picked files, as long as the file ID was granted |
| Trash files (`PATCH trashed`) | Yes | Plausibly yes for picked files (needs test; `drive.file` allows modifying opened files per the scope description) |
| Move to another folder (`addParents/removeParents`) | Any folder | Only if the destination folder was also granted (picked or created by the app). Folders created by SwipeCull (`create_drive_folder`) are app-created, so they should be accessible. Untested. |
| "Resume" a session later | Folder ID stored | Granted file IDs persist per user/app; needs test that grants survive across sessions |
| Re-discovery of new photos in the same folder | Automatic | Requires the user to pick again |

Net: Option A is **feasible for a "pick the photos you want to cull" product** and probably a regression for a
"point at my whole camera roll folder" product. UX changes are significant (rewrite of `static/js/home/drive-picker.js` and the import/browse views).

### 4.4 Spike to settle it (owner/dev action, about half a day)

1. Create a test OAuth client with scope `drive.file` only; enable Picker API; build a minimal page with Picker (`setSelectFolderEnabled(true)`, multiselect on).
2. Pick a folder with ~5 photos. Call `files.list` with `'<folderId>' in parents`. Record whether children are returned.
3. Pick 2 individual photos. Call `files.get?alt=media`, `PATCH trashed=true`, and `PATCH addParents` into (a) an app-created folder and (b) a folder the user picked.
4. Sign out and back in the next day; check the grants persist.
5. Record results in this file. If step 2 returns children and steps 3-4 succeed, Option A keeps nearly all features. If not, decide whether the "pick photos" UX is acceptable.

## 5. Recommended path

### Option A (recommended to try first): migrate to `drive.file` + Picker

- **Verification load:** `drive.file` is non-sensitive, so no sensitive/restricted scope review and **no CASA**. Brand verification (app name/logo on the consent screen) is still advisable for production
  (per https://support.google.com/cloud/answer/13463073 verification is mandatory only for sensitive/restricted scopes; brand verification is needed to show your name and logo).
- **Prereqs:** Picker API enabled, API key restricted to your domain (Picker needs `https://docs.google.com/*` in referrer allowlist per the Picker guide), spike results (4.4), UX redesign.
- **Code touched (not in this PR):** `config/settings.py:149-151`, `apps/home/drive_service.py` (listing functions replaced by per-file operations), `apps/home/views.py` (browse/import views), `static/js/home/drive-picker.js`, templates.
- **Risk:** feature regression if folder grants do not cover children (section 4.2).

### Option B: keep `drive` scope, pass restricted verification + CASA

- Everything in section 7 is mandatory, plus the security hardening from `DEPLOY_READINESS.md` (token encryption at rest, revocation, HTTPS, secure cookies, logging).
- Official ceiling on timeline: "several weeks" for restricted-scope verification; annual revalidation (section 7.4).
- Risk: Google's Drive guide says restricted scopes are limited to certain app types (backup/sync, productivity/education, reporting/security). A photo-culling tool needs a convincing
  justification that `drive.file`/`drive.readonly` cannot do the job. Reviewers may reject it and tell you to use `drive.file` (the guide explicitly recommends migrating).
  Also, `drive.readonly` is **not** a way out: it is also restricted and cannot trash/move anyway.
- Cost/timeline of the assessment is **not stated on the Google or ADA pages I could read** (section 7.4).

**Recommendation:** run the spike (4.4). If `drive.file` + Picker supports "pick folder or photos → cull → trash/move into app-created or picked folder", ship Option A and
skip CASA permanently. Keep Option B only if the spike shows an unacceptable product regression and the owner accepts the assessment effort/cost.

## 6. Google Sign-In (`openid`, `email`, `profile`) notes (applies only if sign-in is built)

- Not implemented today (section 2). Using Google Identity Services / OpenID Connect (https://developers.google.com/identity/openid-connect/openid-connect) with `openid email profile` would be the standard approach.
  The older "Google Sign-In for websites" library is deprecated ("Support for the Google Sign-In library is deprecated", https://developers.google.com/identity/sign-in/web/sign-in); do not build on it.
- Verification requirements for the consent screen/brand (homepage, privacy policy, authorized domain, logo) are the same as in section 7.1 and are listed in https://support.google.com/cloud/answer/13464321.
- Sign-in buttons must follow Google branding guidelines (same page). The current hotlinked icons (`templates/login/login.html:77`, `templates/register/register.html:78`) are not official branded assets from a documented source; replace with the official button.
- Unverified/Testing implication: while publishing status is **Testing**, authorizations expire after 7 days **except** when only `openid`, `userinfo.email`, `userinfo.profile` are requested
  (https://developers.google.com/identity/protocols/oauth2#expiration, https://support.google.com/cloud/answer/15549945).
- Not verified here: any official sentence that explicitly says basic sign-in scopes require no verification. Check the Cloud Console scope table; scopes marked sensitive/restricted show a label there.
- Do not combine sign-in and Drive in a way that forces Drive consent at sign-up; request Drive scope only when the user clicks "Connect Google Drive" (incremental authorization).

## 7. Step-by-step: OAuth consent screen and verification

Sources: https://support.google.com/cloud/answer/13464321 (requirements), https://support.google.com/cloud/answer/13461325 (submitting), https://support.google.com/cloud/answer/10311615 (branding),
https://support.google.com/cloud/answer/13463073 (overview), https://support.google.com/cloud/answer/15549945 (audience/testing). All retrieved 2026-12-21. Page footers were truncated in my reads, and none showed a last-updated date.

### 7.1 Brand / consent-screen checklist (all owner actions, required for any production external app)

1. Buy/choose a production domain and deploy (see `DEPLOY_READINESS.md`; HTTPS only).
2. Homepage on that domain that **describes the app's functionality** and is not just a login page (official wording: "can not be only a login page").
3. **Privacy policy** on the same domain, linked from the homepage and from the OAuth consent screen ("must be linked from the OAuth consent screen").
4. **Terms of Service** URL (field exists; the branding page says these links are required for all external production apps).
5. Add the domain under **Authorized domains** and verify ownership in **Google Search Console** by a project owner/editor.
6. **App name**, **user support email** (monitored; may be a Google Group or the console user's account), **developer contact email** (keep current; Google warns that unanswered notifications can lead to loss of API access).
7. **App logo**: JPG/PNG/BMP, no larger than 1 MB, square 120x120 px recommended (official). The app name shows on the consent screen only after the app is verified.
8. Set **User type: External**. Add exactly the scopes the app uses (Option A: `drive.file`; Option B: `drive`).
9. Click **Verify branding** (automated review "usually completes in a few minutes"; brand results valid 7 days; restricted page says brand verification typically takes 2-3 business days after changes).
10. Publishing status: **Testing** is limited to 100 listed test users and (unless only basic sign-in scopes) authorizations/refresh tokens expire after 7 days. For real users, **publish to production**, then use "Prepare for Verification" and submit (official: apps in development/testing are not applicable for verification).
    Until verified, a production app with sensitive/restricted scopes is capped at 100 new users and shows the unverified-app warning.
11. Add `https://<prod-domain>/drive/callback/` as an **Authorized redirect URI** on the OAuth client; remove localhost URIs from the production client or use a separate dev client. Set `GOOGLE_REDIRECT_URI` to match exactly.

### 7.2 If using `drive.file` only (Option A)

- Steps 7.1.1-7.1.11 plus brand verification. Sensitive/restricted review, demo video, Limited Use justification and CASA are **not** triggered by a non-sensitive scope (https://support.google.com/cloud/answer/13463073).
  Google's Limited Use rules still apply by contract to all API Services data, so keep the privacy-policy disclosure (7.3 item 4).

### 7.3 If staying on `drive` (Option B), additionally

1. **Scope justification** in the verification form: explain why `drive.file` and `drive.readonly` are insufficient. Official guidance: choose "the most narrowly focused scope possible"; reviewers will compare against that.
   Draft points tied to code: arbitrary-folder browsing (`drive_service.py:111-164`), reading images (`:340-350`), trashing (`:353-367`), moving between folders (`:395-428`).
2. **Demo video** (YouTube, **Unlisted**; https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification and https://support.google.com/cloud/answer/13464321). Must:
   - show the end-to-end flow including the OAuth grant process,
   - show the same app and branding submitted for verification,
   - show the consent screen with the **exact scopes** requested, in English, and the browser address bar containing the OAuth **client ID**,
   - demonstrate each feature that uses the scope: connect, browse folders, import, swipe, trash, move-to-folder, disconnect.
   No length limit was stated on the pages I read.
3. **Limited Use** (https://developers.google.com/terms/api-services-user-data-policy, last updated February 15, 2024): use Drive data only for the user-facing features, no ads/sales, no human reading except permitted cases. Add a verbatim-compliant statement to the privacy policy and in-app near the Connect button. Prefer Google's wording for the disclosure; confirm it against the policy page before publishing.
4. **Privacy policy content to add:** what Drive data is accessed (file names, IDs, thumbnails, metadata), what is stored (`MediaFile` rows, tokens), retention, deletion, how to revoke, contact. Cross-check against `apps/home/models.py` fields.
5. **Token handling expectations:** encrypt at rest, revoke at Google on disconnect/delete (currently missing; `DEPLOY_READINESS.md` B5), handle `invalid_grant`. Refresh tokens also die after 6 months of non-use or user revocation, and there is a limit of 100 refresh tokens per Google account per client ID (https://developers.google.com/identity/protocols/oauth2#expiration). `prompt=consent` at `drive_service.py:46` issues a new refresh token every connect, which counts toward that cap.

### 7.4 CASA / security assessment (Option B only)

Facts from official pages (retrieved 2026-12-21):
- Required for restricted scopes when data is stored/transmitted on your servers (Drive scope guide; restricted-scope verification page).
- Based on **CASA** from the App Defense Alliance. All applications "must be revalidated every year" (https://support.google.com/cloud/answer/13465431); the restricted-scope page says re-verification at least every 12 months after the Letter of Assessment approval date.
- Verification review: "can potentially take several weeks"; brand verification 2-3 business days; sensitive-only review up to 10 days.
- ADA lists authorized labs (Bishop Fox, DEKRA, Eydle, Leviathan Security Group, NCC Group, NetSentries, NowSecure (mobile only), Prescient Security, TAC Security, ValueMentor) at https://www.appdefensealliance.org/certification/authorized-labs and the process (pick profile, pick lab, assessment, certification) at https://www.appdefensealliance.org/certification/certify-your-app.
- The CASA overview (https://www.appdefensealliance.org/standards/casa; `appdefensealliance.dev/casa` redirects there) lists six requirement areas: authentication, session management, access control, communications, data validation and sanitization, configuration.

**Could not verify from official pages:** CASA tier numbering as it applies to a given app ("Tier 2" is the commonly cited level, but the pages I read only mention risk-based "assurance levels"
AL1/AL2), the price, and the lab turnaround time. Obtain quotes from two authorized labs. Old URLs such as `appdefensealliance.dev/casa/casa-tier-2/` returned 404.

## 8. Owner-only action list

Google Cloud Console / Google accounts:
- [ ] Create/choose the production Cloud project; configure the OAuth consent screen (7.1); create a **production OAuth web client** with the production redirect URI.
- [ ] Verify the production domain in Google Search Console; add it to Authorized domains.
- [ ] Set support and developer contact emails (monitored mailboxes).
- [ ] Upload a 120x120 logo; click Verify branding; publish to Production; submit for verification when ready.
- [ ] (Option A) Enable Google Picker API; create a restricted API key; run the spike (4.4).
- [ ] (Option B) Record and upload the demo video to YouTube as Unlisted; write the scope justification; engage a CASA authorized lab and budget for annual renewal.

Hosting / DNS / environment:
- [ ] Register a domain, point DNS, provision HTTPS.
- [ ] Provide secrets via env: `SECRET_KEY`, `DEBUG=False`, `ALLOWED_HOSTS`, `DATABASE_URL`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` (see `.env.example`).
- [ ] Rotate the Google client secret and Django `SECRET_KEY` if the repo or any `.env` was ever shared.

Legal / content:
- [ ] Approve and publish the privacy policy and Terms of Service (a lawyer should review; this repo contains neither).
- [ ] Decide Option A vs B after the spike.

Developer follow-ups (separate PRs, not done here): privacy/terms pages and footer links, token encryption and revocation, Option A migration or Option B hardening, hide or implement the Google sign-in buttons.

## 9. Source list (all retrieved 2026-12-21)

- Drive scope guide: https://developers.google.com/workspace/drive/api/guides/api-specific-auth
- Picker overview: https://developers.google.com/workspace/drive/picker/guides/overview
- Picker web guide: https://developers.google.com/workspace/drive/picker/guides/web-picker
- OAuth scopes list (partially read): https://developers.google.com/identity/protocols/oauth2/scopes
- OAuth overview, token expiry/limits: https://developers.google.com/identity/protocols/oauth2#expiration
- OAuth web server flow: https://developers.google.com/identity/protocols/oauth2/web-server
- Verification overview: https://support.google.com/cloud/answer/13463073
- Verification requirements: https://support.google.com/cloud/answer/13464321
- Submitting for verification: https://support.google.com/cloud/answer/13461325
- Branding: https://support.google.com/cloud/answer/10311615
- Audience/testing status: https://support.google.com/cloud/answer/15549945
- When verification is not needed: https://support.google.com/cloud/answer/13464323
- Security assessment: https://support.google.com/cloud/answer/13465431
- Sensitive-scope verification: https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification
- Restricted-scope verification: https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification
- API Services User Data Policy: https://developers.google.com/terms/api-services-user-data-policy
- CASA / ADA: https://www.appdefensealliance.org/standards/casa
- ADA certification and labs: https://www.appdefensealliance.org/certification/certify-your-app and https://www.appdefensealliance.org/certification/authorized-labs
- OpenID Connect: https://developers.google.com/identity/openid-connect/openid-connect
- Google Sign-In (deprecated library): https://developers.google.com/identity/sign-in/web/sign-in

Caveat: the Google pages were read through an automated fetch tool that sometimes returned model-generated summaries or truncated content; the points marked
"could not verify" above should be double-checked in a browser before relying on them.
