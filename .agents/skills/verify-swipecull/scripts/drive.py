#!/usr/bin/env python3
"""Drive SwipeCull's main journeys in a real browser, the way a user would.

Each feature signs in as the scratch test user, makes its own demo session through
the "+ New" dialog, then works the deck with clicks, keys and drags. Outcomes are
checked on screen and in the scratch SQLite database. Screenshots and results.json
go to --evidence-dir.

Network policy: only 127.0.0.1 is the app. Photo and image hosts are answered
locally with generated PNGs, font CSS is answered locally (empty). The Tailwind
CDN script is the one public static asset passed through. Any request to a
Google-owned host is aborted and fails the run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import struct
import sys
import zlib
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

FEATURES = ['swipe-keep-discard', 'review-undo', 'delete-commit']
LOCAL_HOSTS = ('127.0.0.1', 'localhost')
PHOTO_HOSTS = ('picsum.photos', 'images.unsplash.com', 'www.gstatic.com', 'cdn.21st.dev')
PASS_THROUGH_HOSTS = ('cdn.tailwindcss.com',)
TAILWIND_TIMEOUT_MS = 15000
GOOGLE_SUFFIXES = ('google.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com')

DECISIONS_SQL = (
    'SELECT m.file_name, d.decision FROM swipe_decision d '
    'JOIN media_file m ON m.id = d.media_file_id '
    'WHERE d.session_id = ? ORDER BY m.file_name'
)
MEDIA_SQL = 'SELECT file_name FROM media_file WHERE session_id = ? ORDER BY file_name'
SESSION_SQL = 'SELECT status, total_files FROM cull_session WHERE id = ?'


class StepFailed(Exception):
    pass


def png(rgb, width=360, height=480):
    """A solid-colour PNG, so each stubbed photo is visually distinct in screenshots."""
    raw = (b'\x00' + bytes(rgb) * width) * height

    def chunk(tag, data):
        return (struct.pack('>I', len(data)) + tag + data
                + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


class Network:
    """Route handler that keeps every non-local request off the wire."""

    def __init__(self):
        self.stubbed = []
        self.passed_through = []
        self.blocked = []
        self.google = []
        self.tailwind_error = None

    def handle(self, route, request):
        host = urlparse(request.url).hostname or ''
        if host in LOCAL_HOSTS:
            return route.continue_()
        if host == 'fonts.googleapis.com':
            self.stubbed.append(host)
            return route.fulfill(status=200, content_type='text/css', body='')
        if host in PHOTO_HOSTS or host.endswith('.picsum.photos'):
            self.stubbed.append(host)
            rgb = tuple(hashlib.sha256(request.url.encode()).digest()[:3])
            return route.fulfill(status=200, content_type='image/png', body=png(rgb))
        if host in PASS_THROUGH_HOSTS:
            # Bound the CDN fetch: an unresponsive CDN must fail the run, not hang it.
            self.passed_through.append(host)
            try:
                upstream = route.fetch(timeout=TAILWIND_TIMEOUT_MS)
            except Exception as exc:  # noqa: BLE001 - any fetch failure is recorded and aborted
                self.tailwind_error = first_line(exc)
                return route.abort()
            # Playwright hands over the decoded body, so drop the encoding headers
            # (the CDN serves br) or the browser fails to decode the script.
            headers = {k: v for k, v in upstream.headers.items()
                       if k.lower() not in ('content-encoding', 'content-length', 'transfer-encoding')}
            return route.fulfill(status=upstream.status, headers=headers, body=upstream.body())
        if host.endswith(GOOGLE_SUFFIXES):
            self.google.append(request.url)
            return route.abort()
        self.blocked.append(request.url)
        return route.abort()


def first_line(exc):
    text = str(exc).strip()
    return text.splitlines()[0][:400] if text else type(exc).__name__


class FeatureRun:
    def __init__(self, name, page, evidence_dir):
        self.name = name
        self.page = page
        self.dir = evidence_dir / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps = []
        self.count = 0
        self.ok = True

    @contextmanager
    def step(self, label):
        self.count += 1
        slug = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')[:60]
        try:
            yield
        except Exception as exc:  # any failed expectation or check
            shot = self._shot(f'{self.count:02d}-FAIL-{slug}')
            self._record(label, 'fail', f'{type(exc).__name__}: {first_line(exc)}', shot)
            raise StepFailed(label) from exc
        shot = self._shot(f'{self.count:02d}-{slug}')
        self._record(label, 'pass', '', shot)

    def unexpected(self, exc):
        self.count += 1
        shot = self._shot(f'{self.count:02d}-FAIL-unexpected-error')
        self._record('unexpected error', 'fail', f'{type(exc).__name__}: {first_line(exc)}', shot)

    def _shot(self, slug):
        path = self.dir / f'{slug}.png'
        try:
            self.page.screenshot(path=str(path))
            return str(path.relative_to(self.dir.parent))
        except Exception:  # noqa: BLE001 - keep the run going and record it
            return None

    def _record(self, label, status, detail, shot):
        if status == 'fail':
            self.ok = False
        self.steps.append({'step': label, 'status': status, 'detail': detail, 'screenshot': shot})
        suffix = f' -- {detail}' if detail else ''
        print(f'  [{status.upper()}] {self.name}: {label}{suffix}', flush=True)


class Context:
    def __init__(self, base, db):
        self.base = base
        self.db = db


def db_query(db, sql, args=()):
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def sign_in(page, base, username, password):
    page.goto(f'{base}/login/')
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click('form button[type="submit"]')
    page.wait_for_url(f'{base}/')


def create_demo_session(page, base, name, count):
    page.goto(f'{base}/')
    page.locator('button[onclick="openNewSessionModal()"]:visible').first.click()
    expect(page.locator('#new-session-modal')).to_be_visible()
    # Without a connected Drive account the dialog has no source tabs; demo is the default.
    expect(page.locator('#new-session-source')).to_have_value('demo')
    page.fill('#new-folder-name', name)
    page.fill('#new-folder-count', str(count))
    page.click('#new-session-submit')
    page.wait_for_url(re.compile(r'.*/session/\d+/$'))
    return int(re.search(r'/session/(\d+)/$', page.url).group(1))


def act(page, endpoint, trigger):
    """Run trigger(), wait for the POST to endpoint, and return its JSON body."""
    with page.expect_response(
        lambda r: r.request.method == 'POST' and r.url.endswith(endpoint)
    ) as info:
        trigger()
    resp = info.value
    assert resp.status == 200, f'{endpoint} answered {resp.status}: {resp.text()[:200]}'
    return resp.json()


def drag_card(page, dx):
    box = page.locator('#triage-card').bounding_box()
    x0 = box['x'] + box['width'] / 2
    y0 = box['y'] + box['height'] / 3
    page.mouse.move(x0, y0)
    page.mouse.down()
    for i in range(1, 13):
        page.mouse.move(x0 + dx * i / 12, y0)
    page.mouse.up()


def expect_counters(page, kept, trashed, remaining):
    expect(page.locator('#keep-count-text')).to_have_text(f'✓ {kept} kept')
    expect(page.locator('#trash-count-text')).to_have_text(f'✗ {trashed} trashed')
    expect(page.locator('#files-remaining')).to_have_text(str(remaining))


def feature_swipe_keep_discard(ctx, run, page, decide_posts):
    sid = create_demo_session(page, ctx.base, 'Verify swipe keep and discard', 4)

    with run.step('new 4-photo session opens on IMG_0001 with empty counters'):
        expect(page.locator('#img-name')).to_have_text('IMG_0001.jpg')
        expect_counters(page, 0, 0, 4)
        expect(page.locator('#review-trash')).to_be_disabled()
        expect(page.locator('#btn-undo')).to_be_disabled()

    with run.step('Keep button records IMG_0001 as kept and moves to IMG_0002'):
        act(page, '/decide/', lambda: page.click('#btn-keep'))
        expect(page.locator('#img-name')).to_have_text('IMG_0002.jpg')
        expect_counters(page, 1, 0, 3)
        assert db_query(ctx.db, DECISIONS_SQL, (sid,)) == [('IMG_0001.jpg', 'keep')]

    with run.step('ArrowLeft discards IMG_0002, frees 3.4 MB and enables Review'):
        act(page, '/decide/', lambda: page.keyboard.press('ArrowLeft'))
        expect(page.locator('#img-name')).to_have_text('IMG_0003.jpg')
        expect_counters(page, 1, 1, 2)
        expect(page.locator('#space-cleared')).to_have_text('3.4 MB')
        expect(page.locator('#review-trash')).to_be_enabled()
        assert db_query(ctx.db, DECISIONS_SQL, (sid,)) == [
            ('IMG_0001.jpg', 'keep'), ('IMG_0002.jpg', 'trash'),
        ]

    with run.step('dragging the card 200px right keeps IMG_0003'):
        act(page, '/decide/', lambda: drag_card(page, 200))
        expect(page.locator('#img-name')).to_have_text('IMG_0004.jpg')
        expect_counters(page, 2, 1, 1)
        assert ('IMG_0003.jpg', 'keep') in db_query(ctx.db, DECISIONS_SQL, (sid,))

    with run.step('a 30px nudge is not a decision'):
        before = len(decide_posts)
        drag_card(page, 30)
        page.wait_for_timeout(700)
        assert len(decide_posts) == before, 'a 30px drag sent a decision'
        expect(page.locator('#img-name')).to_have_text('IMG_0004.jpg')
        expect_counters(page, 2, 1, 1)


def feature_review_undo(ctx, run, page, decide_posts):
    sid = create_demo_session(page, ctx.base, 'Verify review and undo', 4)

    with run.step('keep IMG_0001 and discard IMG_0002 with the keyboard'):
        act(page, '/decide/', lambda: page.click('#btn-keep'))
        expect(page.locator('#img-name')).to_have_text('IMG_0002.jpg')
        act(page, '/decide/', lambda: page.keyboard.press('ArrowLeft'))
        expect(page.locator('#img-name')).to_have_text('IMG_0003.jpg')
        expect_counters(page, 1, 1, 2)

    with run.step('Undo button restores IMG_0002 and deletes its decision'):
        act(page, '/undo/', lambda: page.click('#btn-undo'))
        expect(page.locator('#img-name')).to_have_text('IMG_0002.jpg')
        expect_counters(page, 1, 0, 3)
        expect(page.locator('#review-trash')).to_be_disabled()
        assert db_query(ctx.db, DECISIONS_SQL, (sid,)) == [('IMG_0001.jpg', 'keep')], \
            'undo left the discarded decision in the database'

    with run.step('Ctrl+Z undoes the keep on IMG_0001 and disables Undo when history is empty'):
        act(page, '/undo/', lambda: page.keyboard.press('Control+z'))
        expect(page.locator('#img-name')).to_have_text('IMG_0001.jpg')
        expect_counters(page, 0, 0, 4)
        expect(page.locator('#btn-undo')).to_be_disabled()
        assert db_query(ctx.db, DECISIONS_SQL, (sid,)) == []


def feature_delete_commit(ctx, run, page, decide_posts):
    sid = create_demo_session(page, ctx.base, 'Verify delete and commit', 4)

    with run.step('discard IMG_0001 and IMG_0002, keep IMG_0003'):
        act(page, '/decide/', lambda: page.keyboard.press('ArrowLeft'))
        expect(page.locator('#img-name')).to_have_text('IMG_0002.jpg')
        act(page, '/decide/', lambda: page.keyboard.press('ArrowLeft'))
        expect(page.locator('#img-name')).to_have_text('IMG_0003.jpg')
        act(page, '/decide/', lambda: page.click('#btn-keep'))
        expect(page.locator('#img-name')).to_have_text('IMG_0004.jpg')
        expect_counters(page, 1, 2, 1)
        expect(page.locator('#review-trash')).to_be_enabled()

    with run.step('Review shows 2 files; Cancel leaves the session unchanged'):
        page.click('#review-trash')
        expect(page.locator('#finalize-modal')).to_be_visible()
        expect(page.locator('#modal-trash-count')).to_have_text('2 files')
        page.locator('#finalize-modal button[onclick="closeModal()"]').first.click()
        expect(page.locator('#finalize-modal')).to_be_hidden()
        assert len(db_query(ctx.db, MEDIA_SQL, (sid,))) == 4, 'Cancel deleted files'
        assert len(db_query(ctx.db, DECISIONS_SQL, (sid,))) == 3, 'Cancel changed decisions'

    with run.step('confirm deletes the 2 discarded files and the toast says so'):
        page.click('#review-trash')
        expect(page.locator('#finalize-modal')).to_be_visible()
        result = act(page, '/finalize/', lambda: page.click('#finalize-confirm-btn'))
        assert result.get('deleted_count') == 2, f'deleted_count was {result.get("deleted_count")}'
        expect(page.locator('#finalize-modal')).to_be_hidden()
        expect(page.locator('#cull-toast')).to_contain_text('Cleanup complete: 2 files removed.')
        assert [r[0] for r in db_query(ctx.db, MEDIA_SQL, (sid,))] == ['IMG_0003.jpg', 'IMG_0004.jpg']
        assert db_query(ctx.db, SESSION_SQL, (sid,))[0][1] == 2, 'total_files not updated'

    with run.step('keeping the last photo shows Session Complete and completes the session'):
        act(page, '/decide/', lambda: page.click('#btn-keep'))
        expect(page.locator('#card-wrapper')).to_contain_text('Session Complete')
        expect(page.locator('#triage-card')).to_have_count(0)
        assert db_query(ctx.db, SESSION_SQL, (sid,))[0][0] == 'completed'


FEATURE_FUNCS = {
    'swipe-keep-discard': feature_swipe_keep_discard,
    'review-undo': feature_review_undo,
    'delete-commit': feature_delete_commit,
}


def run_feature(name, context, ctx, evidence_dir):
    page = context.new_page()
    page_errors = []
    decide_posts = []
    page.on('pageerror', lambda exc: page_errors.append(f'pageerror: {exc}'))
    page.on('response', lambda r: page_errors.append(f'HTTP {r.status} {r.url}')
            if r.status >= 500 and urlparse(r.url).hostname in LOCAL_HOSTS else None)
    page.on('request', lambda r: decide_posts.append(r.url)
            if r.method == 'POST' and r.url.endswith('/decide/') else None)
    run = FeatureRun(name, page, evidence_dir)
    print(f'feature: {name}', flush=True)
    try:
        FEATURE_FUNCS[name](ctx, run, page, decide_posts)
    except StepFailed:
        pass
    except Exception as exc:  # noqa: BLE001 - record and continue  # outside a step, e.g. while creating the session
        run.unexpected(exc)
    try:
        with run.step('no uncaught page errors or local 5xx responses'):
            assert not page_errors, '; '.join(page_errors[:3])
    except StepFailed:
        pass
    page.close()
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--db', required=True, help='scratch SQLite database the app writes to')
    parser.add_argument('--evidence-dir', required=True)
    parser.add_argument('--feature', default='all', choices=['all', *FEATURES])
    args = parser.parse_args()

    username = os.environ.get('VERIFY_USERNAME', 'verify-user')
    password = os.environ.get('VERIFY_PASSWORD', '')
    if not password:
        sys.exit('VERIFY_PASSWORD is not set; run through scripts/verify.sh')

    evidence = Path(args.evidence_dir)
    evidence.mkdir(parents=True, exist_ok=True)
    names = FEATURES if args.feature == 'all' else [args.feature]
    ctx = Context(args.base_url.rstrip('/'), args.db)
    net = Network()
    report = {
        'started': datetime.now(UTC).isoformat(),
        'base_url': ctx.base,
        'features': {},
    }
    all_ok = True

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={'width': 1280, 'height': 800})
        context.route('**/*', net.handle)
        try:
            sign_in(context.new_page(), ctx.base, username, password)
        except Exception as exc:  # noqa: BLE001 - record and continue
            print(f'  [FAIL] sign in as the scratch test user: {first_line(exc)}')
            report['login'] = {'ok': False, 'error': first_line(exc)}
            all_ok = False
            names = []
        else:
            report['login'] = {'ok': True}

        for name in names:
            run = run_feature(name, context, ctx, evidence)
            report['features'][name] = {'ok': run.ok, 'steps': run.steps}
            all_ok = all_ok and run.ok
        browser.close()

    print('network: non-local requests', flush=True)
    google_ok = not net.google
    print(f'  [{"PASS" if google_ok else "FAIL"}] no request reached a Google-owned host'
          f' ({len(net.google)} attempt(s))', flush=True)
    report['network'] = {
        'stubbed_hosts': sorted(set(net.stubbed)),
        'passed_through_hosts': sorted(set(net.passed_through)),
        'blocked_urls': net.blocked[:50],
        'blocked_count': len(net.blocked),
        'google_attempts': net.google,
        'tailwind_error': net.tailwind_error,
    }
    if net.tailwind_error:
        print(f'  [FAIL] cdn.tailwindcss.com fetch failed: {net.tailwind_error}', flush=True)
    report['ok'] = bool(all_ok and google_ok and not net.tailwind_error)
    report['finished'] = datetime.now(UTC).isoformat()
    (evidence / 'results.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(f'results: {evidence / "results.json"}', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
