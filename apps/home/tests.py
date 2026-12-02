import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import CullSession, DriveConnection, MediaFile, SwipeDecision


class HomeSwipeFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='alice', password='secret')
        self.other = User.objects.create_user(username='bob', password='secret')
        self.conn = DriveConnection.objects.create(user=self.user, access_token='demo')
        self.session = CullSession.objects.create(
            user=self.user,
            drive_connection=self.conn,
            folder_name='Trip Photos',
            folder_id='trip-1',
            total_files=2,
        )
        self.file1 = MediaFile.objects.create(
            session=self.session,
            drive_file_id='demo-1',
            file_name='IMG_01.jpg',
            file_size_mb='4.00',
            width=4000,
            height=3000,
        )
        self.file2 = MediaFile.objects.create(
            session=self.session,
            drive_file_id='demo-2',
            file_name='IMG_02.jpg',
            file_size_mb='2.50',
            width=3000,
            height=3000,
        )

    def test_home_renders_active_session_data(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['active_session'], self.session)
        self.assertEqual(resp.context['session_data']['total'], 2)
        self.assertEqual(len(resp.context['session_data']['photos']), 2)

    def test_other_user_cannot_access_session(self):
        self.client.force_login(self.other)
        resp = self.client.get(reverse('session_detail', args=[self.session.id]))
        self.assertEqual(resp.status_code, 404)

    def test_decide_completes_session_and_undo_reopens_it(self):
        self.client.force_login(self.user)

        r1 = self.client.post(
            reverse('decide_file', args=[self.session.id]),
            data=json.dumps({'media_file_id': self.file1.id, 'decision': 'keep'}),
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 200)
        d1 = r1.json()
        self.assertEqual(d1['kept_count'], 1)
        self.assertEqual(d1['remaining'], 1)
        self.assertEqual(d1['session_status'], 'active')

        r2 = self.client.post(
            reverse('decide_file', args=[self.session.id]),
            data=json.dumps({'media_file_id': self.file2.id, 'decision': 'trash'}),
            content_type='application/json',
        )
        self.assertEqual(r2.status_code, 200)
        d2 = r2.json()
        self.assertEqual(d2['trashed_count'], 1)
        self.assertEqual(d2['space_cleared_mb'], 2.5)
        self.assertEqual(d2['remaining'], 0)
        self.assertEqual(d2['session_status'], 'completed')

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, 'completed')

        r_undo = self.client.post(reverse('undo_decision', args=[self.session.id]))
        self.assertEqual(r_undo.status_code, 200)
        du = r_undo.json()
        self.assertEqual(du['restored_photo']['id'], self.file2.id)
        self.assertEqual(du['trashed_count'], 0)
        self.assertEqual(du['remaining'], 1)
        self.assertEqual(du['session_status'], 'active')
        self.assertEqual(SwipeDecision.objects.filter(session=self.session).count(), 1)

    def test_finalize_session_deletes_trashed_files(self):
        self.client.force_login(self.user)
        SwipeDecision.objects.create(
            media_file=self.file1, session=self.session, user=self.user, decision='keep'
        )
        SwipeDecision.objects.create(
            media_file=self.file2, session=self.session, user=self.user, decision='trash'
        )

        resp = self.client.post(reverse('finalize_session', args=[self.session.id]))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['deleted_count'], 1)
        self.assertEqual(data['freed_mb'], 2.5)
        self.assertEqual(data['kept_count'], 1)
        self.assertEqual(data['trashed_count'], 0)
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['session_status'], 'completed')

        self.session.refresh_from_db()
        self.assertEqual(self.session.total_files, 1)
        self.assertEqual(self.session.status, 'completed')
        self.assertFalse(MediaFile.objects.filter(pk=self.file2.id).exists())
        self.assertTrue(MediaFile.objects.filter(pk=self.file1.id).exists())

    def test_create_session_populates_files_and_redirects(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('create_session'),
            data={'folder_name': 'Weekend Hike', 'count': 6},
        )
        self.assertEqual(resp.status_code, 302)
        created = CullSession.objects.get(user=self.user, folder_name='Weekend Hike')
        self.assertEqual(created.total_files, 6)
        self.assertEqual(created.media_files.count(), 6)
        self.assertRedirects(resp, reverse('session_detail', args=[created.id]))

    def test_decision_log_join_view(self):
        SwipeDecision.objects.create(
            media_file=self.file1, session=self.session, user=self.user, decision='keep'
        )
        other_conn = DriveConnection.objects.create(user=self.other, access_token='other-demo')
        other_session = CullSession.objects.create(
            user=self.other, drive_connection=other_conn, folder_name='Other Folder', folder_id='other-1'
        )
        other_file = MediaFile.objects.create(
            session=other_session, drive_file_id='other-f-1', file_name='OTHER.jpg'
        )
        SwipeDecision.objects.create(
            media_file=other_file, session=other_session, user=self.other, decision='trash'
        )

        self.client.force_login(self.user)
        resp = self.client.get(reverse('decision_log'))
        self.assertEqual(resp.status_code, 200)
        decisions = list(resp.context['decisions'])
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0].media_file.file_name, 'IMG_01.jpg')
        self.assertEqual(decisions[0].session.folder_name, 'Trip Photos')
        self.assertNotIn('generated_sql', resp.context)
        self.assertNotContains(resp, 'Generated Django ORM SQL')
        self.assertNotContains(resp, '1 decision\n')
        self.assertNotContains(resp, 'aria-label="Decision log pagination"')

    def test_decision_log_paginates_filtered_rows_without_limiting_totals_or_csv(self):
        files = MediaFile.objects.bulk_create([
            MediaFile(session=self.session, drive_file_id=f'page-{i}', file_name=f'Hike & Snow {i:02}.jpg')
            for i in range(26)
        ])
        matches = SwipeDecision.objects.bulk_create([
            SwipeDecision(media_file=photo, session=self.session, user=self.user, decision='keep')
            for photo in files
        ])
        SwipeDecision.objects.filter(pk__in=[d.pk for d in matches]).update(decided_at=timezone.now())
        SwipeDecision.objects.create(media_file=self.file1, session=self.session, user=self.user, decision='trash')
        self.client.force_login(self.user)
        url = reverse('decision_log')
        filters = {'decision': 'keep', 'session': str(self.session.pk), 'q': 'Hike & Snow'}
        expected = [d.pk for d in reversed(matches)]

        first = self.client.get(url, {**filters, 'page': 'invalid'})
        self.assertEqual([d.pk for d in first.context['decisions']], expected[:25])
        self.assertEqual(first.context['summary']['total'], 26)
        self.assertContains(first, 'Page 1 of 2')
        self.assertContains(first, f'?decision=keep&amp;session={self.session.pk}&amp;q=Hike+%26+Snow&amp;page=2')

        last = self.client.get(url, {**filters, 'page': 99})
        self.assertEqual([d.pk for d in last.context['decisions']], expected[25:])
        self.assertEqual(last.context['summary']['total'], 26)
        self.assertContains(last, 'Page 2 of 2')
        self.assertContains(last, f'?decision=keep&amp;session={self.session.pk}&amp;q=Hike+%26+Snow&amp;page=1')

        export = self.client.get(reverse('export_decisions_csv'), {**filters, 'page': 2})
        self.assertEqual(len(export.content.decode().splitlines()), 27)

    def test_sessions_with_decisions_subquery_view(self):
        empty_session = CullSession.objects.create(
            user=self.user,
            drive_connection=self.conn,
            folder_name='Empty Session',
            folder_id='empty-1',
            status='active',
        )
        completed_session = CullSession.objects.create(
            user=self.user,
            drive_connection=self.conn,
            folder_name='Completed Session',
            folder_id='comp-1',
            status='completed',
        )
        comp_file = MediaFile.objects.create(
            session=completed_session, drive_file_id='comp-f-1', file_name='COMP.jpg'
        )
        SwipeDecision.objects.create(
            media_file=self.file1, session=self.session, user=self.user, decision='keep'
        )
        SwipeDecision.objects.create(
            media_file=comp_file, session=completed_session, user=self.user, decision='keep'
        )

        self.client.force_login(self.user)
        resp = self.client.get(reverse('sessions_with_decisions'))
        self.assertEqual(resp.status_code, 200)
        sessions = list(resp.context['sessions'])
        self.assertEqual(sessions, [self.session])
        self.assertNotIn(empty_session, sessions)
        self.assertNotIn(completed_session, sessions)
        self.assertNotContains(resp, 'Generated Django ORM SQL')
        self.assertNotIn('generated_sql', resp.context)

    def test_decision_log_filtering_summary_and_csv_export(self):
        SwipeDecision.objects.create(
            media_file=self.file1, session=self.session, user=self.user, decision='keep'
        )
        SwipeDecision.objects.create(
            media_file=self.file2, session=self.session, user=self.user, decision='trash'
        )
        self.client.force_login(self.user)

        resp = self.client.get(reverse('decision_log'), {'decision': 'trash', 'q': 'IMG_02'})
        self.assertEqual(resp.status_code, 200)
        decisions = list(resp.context['decisions'])
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0].media_file.file_name, 'IMG_02.jpg')
        self.assertEqual(resp.context['summary']['trashed'], 1)
        self.assertEqual(resp.context['summary']['kept'], 0)
        self.assertEqual(float(resp.context['summary']['trashed_mb']), 2.5)

        csv_resp = self.client.get(reverse('export_decisions_csv'), {'decision': 'keep'})
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp['Content-Type'], 'text/csv')
        body = csv_resp.content.decode('utf-8')
        self.assertIn('IMG_01.jpg', body)
        self.assertNotIn('IMG_02.jpg', body)

    def test_analytics_view_aggregations(self):
        SwipeDecision.objects.create(
            media_file=self.file1, session=self.session, user=self.user, decision='keep'
        )
        SwipeDecision.objects.create(
            media_file=self.file2, session=self.session, user=self.user, decision='trash'
        )
        self.client.force_login(self.user)
        resp = self.client.get(reverse('analytics'))
        self.assertEqual(resp.status_code, 200)
        overview = resp.context['overview']
        self.assertEqual(overview['total_sessions'], 1)
        self.assertEqual(overview['total_kept'], 1)
        self.assertEqual(overview['total_trashed'], 1)
        self.assertEqual(overview['keep_rate'], 50)
        self.assertEqual(float(overview['total_trashed_mb']), 2.5)

    def test_create_session_with_provider_and_delete_session(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('create_session'),
            data={'folder_name': 'Dropbox Backup', 'provider': 'dropbox', 'count': 4},
        )
        self.assertEqual(resp.status_code, 302)
        created = CullSession.objects.get(user=self.user, folder_name='Dropbox Backup')
        self.assertEqual(created.drive_connection.provider, 'dropbox')
        self.assertEqual(created.total_files, 4)

        # Other user cannot delete this session
        self.client.force_login(self.other)
        forbidden = self.client.post(reverse('delete_session', args=[created.id]))
        self.assertEqual(forbidden.status_code, 404)
        self.assertTrue(CullSession.objects.filter(pk=created.id).exists())

        # Owner can delete and redirect back to analytics
        self.client.force_login(self.user)
        deleted = self.client.post(
            reverse('delete_session', args=[created.id]),
            data={'next': reverse('analytics')},
        )
        self.assertRedirects(deleted, reverse('analytics'))
        self.assertFalse(CullSession.objects.filter(pk=created.id).exists())

    def test_home_renders_shortcuts_modal_and_analytics_link(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'shortcuts-modal')
        self.assertContains(resp, 'Skip photo')
        self.assertContains(resp, 'Shift+Tab')
        self.assertContains(resp, reverse('analytics'))

    def test_home_shows_a_visible_undo_label(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))

        self.assertEqual(resp.status_code, 200)
        self.assertRegex(
            resp.content.decode(),
            r'(?s)<button\b[^>]*\bid="btn-undo"[^>]*>(?:(?!</button>).)*</svg>\s*Undo\s*(?:<kbd\b|</button>)',
        )

    def test_home_places_zoom_controls_with_the_photo(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))

        self.assertContains(resp, 'aria-label="Photo zoom"')
        self.assertLess(resp.content.index(b'id="btn-zoom-in"'), resp.content.index(b'id="btn-trash"'))

    def test_home_distinguishes_marked_files_from_freed_storage(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))

        self.assertContains(resp, 'Size marked for trash')
        self.assertNotContains(resp, 'Drive storage used')
        self.assertNotContains(resp, 'Session Time')
        self.assertNotContains(resp, 'permanently move')

    def test_home_without_sessions_labels_the_demo_deck(self):
        CullSession.objects.filter(user=self.user).delete()
        self.client.force_login(self.user)
        resp = self.client.get(reverse('home'))

        self.assertContains(resp, 'Sample photos')
        self.assertNotContains(resp, 'selectFolder(')

    def test_signed_in_pages_share_navigation_and_mark_the_current_page(self):
        self.client.force_login(self.user)
        workspace_destinations = ('home', 'analytics', 'decision_log', 'sessions_with_decisions')
        account_destinations = ('profile', 'user_settings')
        pages = [(reverse(name), name) for name in workspace_destinations + account_destinations]
        pages.append((reverse('session_detail', args=[self.session.pk]), 'home'))
        for url, active in pages:
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertTemplateUsed(resp, 'includes/signed_in_header.html')
                header = resp.content.decode().split('<header', 1)[1].split('</header>', 1)[0]
                nav = header.split('<nav', 1)[1].split('</nav>', 1)[0]
                account_menu = header.split('id="account-menu"', 1)[1].split('<!-- Mobile Workspace Drawer -->', 1)[0]

                # 4 workspace links in order, each with an icon
                workspace_links = [nav.index(f'href="{reverse(name)}"') for name in workspace_destinations]
                self.assertEqual(workspace_links, sorted(workspace_links))
                self.assertEqual(nav.count('<svg '), 4)
                for account_name in account_destinations:
                    self.assertNotIn(f'href="{reverse(account_name)}"', nav)

                # Account dropdown holds Profile, Settings, and POST Sign out with icons
                account_links = [account_menu.index(f'href="{reverse(name)}"') for name in account_destinations]
                self.assertEqual(account_links, sorted(account_links))
                self.assertIn(f'method="post" action="{reverse("logout")}"', account_menu)
                self.assertIn(f'@{self.user.username}', account_menu)
                self.assertEqual(account_menu.count('<svg '), 3)

                # Active page indicator matches workspace nav or account dropdown
                if active in workspace_destinations:
                    self.assertEqual(nav.count('aria-current="page"'), 1)
                    self.assertIn(f'href="{reverse(active)}" aria-current="page"', nav)
                    self.assertEqual(account_menu.count('aria-current="page"'), 0)
                else:
                    self.assertEqual(nav.count('aria-current="page"'), 0)
                    self.assertEqual(account_menu.count('aria-current="page"'), 1)
                    self.assertIn(f'href="{reverse(active)}" role="menuitem" aria-current="page"', account_menu)

                self.assertNotIn('toggleShortcutsModal', header)
                self.assertNotIn(reverse('google_drive_connect'), header)

    def test_profile_and_settings_render_unified_nav_and_favicon(self):
        self.client.force_login(self.user)
        for url_name in ('profile', 'user_settings'):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, reverse('analytics'))
            self.assertContains(resp, reverse('decision_log'))
            self.assertContains(resp, 'rel="icon"')


class GoogleDriveIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='alice', password='secret')
        self.other = User.objects.create_user(username='bob', password='secret')
        self.client.force_login(self.user)

    @override_settings(GOOGLE_CLIENT_ID='', GOOGLE_CLIENT_SECRET='')
    def test_connect_warns_when_oauth_not_configured(self):
        resp = self.client.get(reverse('google_drive_connect'), follow=True)
        self.assertEqual(resp.status_code, 200)
        messages_list = [str(m) for m in resp.context['messages']]
        self.assertTrue(any('not configured' in m for m in messages_list))

    @override_settings(
        GOOGLE_CLIENT_ID='test-client-id',
        GOOGLE_CLIENT_SECRET='test-client-secret',
        GOOGLE_REDIRECT_URI='http://localhost:8000/drive/callback/',
    )
    def test_connect_redirects_to_google_and_callback_saves_tokens(self):
        connect_resp = self.client.get(reverse('google_drive_connect'))
        self.assertEqual(connect_resp.status_code, 302)
        self.assertIn('accounts.google.com/o/oauth2/v2/auth', connect_resp['Location'])
        state = self.client.session['google_oauth_state']

        mock_token_resp = MagicMock(ok=True, status_code=200)
        mock_token_resp.json.return_value = {
            'access_token': 'real-access-token',
            'refresh_token': 'real-refresh-token',
            'expires_in': 3600,
        }
        with patch('apps.home.drive_service.requests.post', return_value=mock_token_resp) as mock_post:
            cb_resp = self.client.get(
                reverse('google_drive_callback'),
                {'code': 'auth-code-123', 'state': state},
            )

        self.assertRedirects(cb_resp, reverse('home'))
        mock_post.assert_called_once()
        conn = DriveConnection.objects.get(user=self.user, provider='google_drive')
        self.assertTrue(conn.is_active)
        self.assertEqual(conn.access_token, 'real-access-token')
        self.assertEqual(conn.refresh_token, 'real-refresh-token')

    def test_callback_rejects_invalid_state(self):
        session = self.client.session
        session['google_oauth_state'] = 'expected-state'
        session.save()

        resp = self.client.get(
            reverse('google_drive_callback'),
            {'code': 'abc', 'state': 'wrong-state'},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(DriveConnection.objects.filter(user=self.user).exists())

    @override_settings(GOOGLE_CLIENT_ID='cid', GOOGLE_CLIENT_SECRET='csec')
    def test_folders_endpoint_refreshes_expired_token(self):
        conn = DriveConnection.objects.create(
            user=self.user,
            provider='google_drive',
            access_token='expired-token',
            refresh_token='refresh-123',
            token_expiry=timezone.now() - timedelta(minutes=5),
            is_active=True,
        )

        mock_refresh = MagicMock(ok=True, status_code=200)
        mock_refresh.json.return_value = {'access_token': 'new-token', 'expires_in': 3600}

        mock_folders = MagicMock(ok=True, status_code=200)
        mock_folders.json.return_value = {
            'files': [{'id': 'fld-1', 'name': 'Vacation 2026', 'modifiedTime': '2026-07-01T10:00:00Z'}]
        }

        with (
            patch('apps.home.drive_service.requests.post', return_value=mock_refresh),
            patch('apps.home.drive_service.requests.get', return_value=mock_folders) as mock_get,
        ):
            resp = self.client.get(reverse('google_drive_folders'))

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['folders'][0]['id'], 'root')
        self.assertEqual(data['folders'][1]['name'], 'Vacation 2026')
        conn.refresh_from_db()
        self.assertEqual(conn.access_token, 'new-token')
        self.assertEqual(mock_get.call_args.kwargs['headers']['Authorization'], 'Bearer new-token')

    def test_my_drive_contents_is_scoped_and_paginated(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        page = MagicMock(ok=True)
        page.json.return_value = {'nextPageToken': 'next', 'files': [
            {'id': 'nested', 'name': 'Nested', 'mimeType': 'application/vnd.google-apps.folder'},
            {'id': 'photo', 'name': 'Photo', 'mimeType': 'image/jpeg'},
            {'id': 'shortcut', 'name': 'Shortcut', 'mimeType': 'application/vnd.google-apps.shortcut'},
        ]}
        with patch('apps.home.drive_service.requests.get', return_value=page) as upstream:
            response = self.client.get('/drive/contents/', {'page': 'previous'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.json()['items']], ['nested', 'photo'])
        self.assertEqual(response.json()['next'], 'next')
        self.assertIn("'root' in parents", upstream.call_args.kwargs['params']['q'])
        self.assertEqual(upstream.call_args.kwargs['params']['pageToken'], 'previous')
        self.assertEqual(upstream.call_args.kwargs['headers']['Authorization'], 'Bearer owner-token')

    def test_my_drive_folder_and_import_are_bound_to_connected_account(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        page = MagicMock(ok=True)
        page.json.return_value = {'files': [
            {'id': 'nested', 'name': 'Nested', 'mimeType': 'application/vnd.google-apps.folder'},
        ]}
        with patch('apps.home.drive_service.requests.get', return_value=page):
            folder = self.client.get('/drive/contents/').json()['items'][0]['key']
        job = self.client.post('/drive/import/', {'folder': folder}).json()['url']
        other = User.objects.create_user('other-drive-user')
        DriveConnection.objects.create(user=other, access_token='other-token')
        self.client.force_login(other)
        with patch('apps.home.drive_service.requests.get') as upstream:
            self.assertEqual(self.client.get('/drive/contents/', {'folder': folder}).status_code, 400)
            self.assertEqual(self.client.post('/drive/import/', {'folder': folder}).status_code, 400)
            self.assertEqual(self.client.post(job, {'action': 'step'}).status_code, 404)
        upstream.assert_not_called()

    def test_progressive_import_opens_before_exhaustion_and_blocks_cleanup(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        started = self.client.post('/drive/import/', {'folder': '', 'name': 'My Drive'})
        self.assertEqual(started.status_code, 200)
        url = started.json()['url']
        page = MagicMock(ok=True)
        page.json.return_value = {'nextPageToken': 'next', 'files': [
            {'id': 'first', 'name': 'First.jpg', 'mimeType': 'image/jpeg'},
        ]}
        with patch('apps.home.drive_service.requests.get', return_value=page):
            batch = self.client.post(url, {'action': 'step'}).json()
        self.assertEqual(batch['state'], 'loading')
        self.assertTrue(batch['session_url'])
        self.assertEqual([p['name'] for p in batch['photos']], ['First.jpg'])
        self.assertEqual(self.client.post(batch['session_url'] + 'finalize/').status_code, 409)
        stopped = self.client.post(url, {'action': 'stop'}).json()
        self.assertEqual(stopped['state'], 'closed')
        self.assertEqual(self.client.post(batch['session_url'] + 'finalize/').status_code, 200)

    def test_import_cancel_and_exhaustion_do_not_create_empty_sessions(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        cancelled = self.client.post('/drive/import/').json()['url']
        self.assertIsNone(self.client.post(cancelled, {'action': 'cancel'}).json()['session_url'])
        with patch('apps.home.drive_service.requests.get') as upstream:
            self.assertEqual(self.client.post(cancelled, {'action': 'step'}).json()['state'], 'closed')
        upstream.assert_not_called()
        empty = self.client.post('/drive/import/').json()['url']
        page = MagicMock(ok=True)
        page.json.return_value = {'files': []}
        with patch('apps.home.drive_service.requests.get', return_value=page):
            result = self.client.post(empty, {'action': 'step'}).json()
        self.assertEqual(result['state'], 'closed')
        self.assertIsNone(result['session_url'])
        self.assertFalse(CullSession.objects.filter(user=self.user).exists())

    def test_cancel_wins_against_a_late_first_batch(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        endpoint = self.client.post('/drive/import/').json()['url']

        def delayed_response(*args, **kwargs):
            cancel = self.client.post(endpoint, {'action': 'cancel'}).json()
            self.assertEqual(cancel['state'], 'closed')
            page = MagicMock(ok=True)
            page.json.return_value = {'files': [
                {'id': 'late', 'name': 'Late.jpg', 'mimeType': 'image/jpeg'},
            ]}
            return page

        with patch('apps.home.drive_service.requests.get', side_effect=delayed_response):
            batch = self.client.post(endpoint, {'action': 'step', 'version': 0}).json()
        self.assertEqual(batch['state'], 'closed')
        self.assertIsNone(batch['session_url'])
        self.assertEqual(batch['photos'], [])

    def test_recursive_import_confirmation_breadth_first_retry_and_resume(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        self.assertEqual(self.client.post('/drive/import/', {'recursive': '1'}).status_code, 400)
        kickoff = self.client.post('/drive/import/', {'recursive': '1', 'confirm_root': '1'}).json()
        folders = {'root': ['alpha', 'beta'], 'alpha': ['nested'], 'beta': [], 'nested': []}
        seen = []
        failed_once = False

        def list_page(url, **kwargs):
            nonlocal failed_once
            query = kwargs['params']['q']
            folder = query.split("'")[1]
            if 'image/' in query:
                seen.append(folder)
                if folder == 'beta' and not failed_once:
                    failed_once = True
                    return MagicMock(ok=False)
                items = [{'id': folder + '-photo', 'name': folder + '.jpg', 'mimeType': 'image/jpeg'}]
            else:
                items = [{'id': child, 'name': child, 'mimeType': 'application/vnd.google-apps.folder'}
                         for child in folders[folder]]
                items.append({'id': 'elsewhere', 'name': 'Shortcut', 'mimeType': 'application/vnd.google-apps.shortcut'})
            response = MagicMock(ok=True)
            response.json.return_value = {'files': items}
            return response

        url = kickoff['url']
        with patch('apps.home.drive_service.requests.get', side_effect=list_page):
            result = self.client.post(url, {'action': 'step', 'version': 0}).json()
            session_url = result['session_url']
            self.assertEqual(result['state'], 'loading')
            first = result['photos'][0]
            decision = self.client.post(session_url + 'decide/', {'media_file_id': first['id'], 'decision': 'keep'},
                                        content_type='application/json').json()
            self.assertEqual(decision['session_status'], 'active')
            self.assertEqual(self.client.get(session_url).context['session_data']['import_version'], result['version'])
            self.client.post(url, {'action': 'step', 'version': 0})
            for _ in range(12):
                result = self.client.post(url, {'action': 'retry' if result['state'] == 'failed' else 'step',
                                                'version': result['version']}).json()
                if result['state'] == 'closed':
                    break
        self.assertEqual(seen, ['root', 'alpha', 'beta', 'beta', 'nested'])
        self.assertEqual(result['state'], 'closed')
        self.assertEqual(result['total'], 4)
        self.assertEqual([p['name'] for p in result['photos']], ['alpha.jpg', 'beta.jpg', 'nested.jpg'])
        self.assertEqual(self.client.get(session_url).context['session_data']['kept_count'], 1)

    def test_progressive_import_caps_queue_and_stops_fetching(self):
        DriveConnection.objects.create(user=self.user, access_token='owner-token')
        url = self.client.post('/drive/import/').json()['url']

        def list_page(url, **kwargs):
            start = int(kwargs['params'].get('pageToken', '0'))
            page = MagicMock(ok=True)
            page.json.return_value = {'nextPageToken': str(start + 16), 'files': [
                {'id': f'photo-{index}', 'name': f'{index}.jpg', 'mimeType': 'image/jpeg'}
                for index in range(start, start + 16)]}
            return page

        with patch('apps.home.drive_service.requests.get', side_effect=list_page) as upstream:
            result = {'version': 0}
            for _ in range(7):
                result = self.client.post(url, {'action': 'step', 'version': result['version']}).json()
            self.client.post(url, {'action': 'step'})
        self.assertEqual(upstream.call_count, 7)
        self.assertEqual(result['state'], 'closed')
        self.assertEqual(result['total'], 100)
        self.assertEqual([p['name'] for p in result['photos']], [f'{i}.jpg' for i in range(100)])

    def _existing_drive_import(self):
        connection = DriveConnection.objects.create(
            user=self.user, provider='google_drive', access_token='valid-token',
            refresh_token='refresh-123', token_expiry=timezone.now() + timedelta(hours=1),
            is_active=True,
        )
        session = CullSession.objects.create(
            user=self.user, drive_connection=connection, folder_id='original',
            folder_name='Original', total_files=1,
        )
        media = MediaFile.objects.create(
            session=session, drive_file_id='shared-file', file_name='Original.jpg',
        )
        decision = SwipeDecision.objects.create(
            media_file=media, session=session, user=self.user, decision='keep',
        )
        return session, media, decision

    def _reimport_drive_file(self, *responses):
        with patch('apps.home.drive_service.requests.get', side_effect=responses):
            return self.client.post(reverse('create_session'), {
                'source': 'google_drive', 'drive_folder_id': 'new-folder',
            })

    def test_repeat_drive_import_preserves_original_session(self):
        original, media, decision = self._existing_drive_import()
        page = MagicMock(ok=True)
        page.json.return_value = {'files': [{'id': 'shared-file', 'name': 'New.jpg'}]}

        response = self._reimport_drive_file(page)

        new_session = CullSession.objects.get(user=self.user, folder_id='new-folder')
        self.assertRedirects(response, reverse('session_detail', args=[new_session.pk]))
        media.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(media.session_id, original.pk)
        self.assertEqual(media.file_name, 'Original.jpg')
        self.assertEqual(original.total_files, 1)
        self.assertTrue(original.swipe_decisions.filter(pk=decision.pk, media_file=media).exists())
        self.assertEqual(new_session.media_files.get().drive_file_id, 'shared-file')
        self.assertEqual(new_session.total_files, 1)

    def test_later_drive_page_failure_preserves_original_session(self):
        original, media, decision = self._existing_drive_import()
        page = MagicMock(ok=True)
        page.json.return_value = {
            'files': [{'id': 'shared-file'}, {'id': 'new-file'}], 'nextPageToken': 'next',
        }
        error = MagicMock(ok=False, status_code=503, text='Unavailable')

        response = self._reimport_drive_file(page, error)

        self.assertRedirects(response, reverse('home'))
        self.assertFalse(CullSession.objects.filter(user=self.user, folder_id='new-folder').exists())
        self.assertFalse(MediaFile.objects.filter(drive_file_id='new-file').exists())
        self.assertTrue(original.media_files.filter(pk=media.pk).exists())
        self.assertTrue(SwipeDecision.objects.filter(pk=decision.pk, media_file=media).exists())

    def _mark_drive_file_for_cleanup(self):
        session, media, decision = self._existing_drive_import()
        media.file_size_mb = '3.00'
        media.save(update_fields=['file_size_mb'])
        decision.decision = 'trash'
        decision.save(update_fields=['decision'])
        return session, media, decision

    def test_finalize_preserves_drive_decision_after_disconnect(self):
        session, media, decision = self._mark_drive_file_for_cleanup()
        self.client.post(reverse('google_drive_disconnect'))

        with patch('apps.home.drive_service.requests.patch') as remote_trash:
            response = self.client.post(reverse('finalize_session', args=[session.pk]))

        remote_trash.assert_not_called()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['deleted_count'], 0)
        self.assertEqual(data['freed_mb'], 0)
        self.assertEqual(data['trashed_count'], 1)
        self.assertTrue(data['drive_errors'])
        self.assertFalse(data['drive_synced'])
        self.assertTrue(session.media_files.filter(pk=media.pk).exists())
        self.assertTrue(session.swipe_decisions.filter(pk=decision.pk).exists())

    def test_finalize_retries_only_unconfirmed_drive_files(self):
        session, retained, decision = self._mark_drive_file_for_cleanup()
        confirmed = MediaFile.objects.create(
            session=session, drive_file_id='confirmed-file', file_name='Confirmed.jpg', file_size_mb='2.00',
        )
        SwipeDecision.objects.create(media_file=confirmed, session=session, user=self.user, decision='trash')
        url = reverse('finalize_session', args=[session.pk])

        def trash_response(url, **kwargs):
            if url.endswith('/shared-file'):
                return MagicMock(ok=False, status_code=404, text='Not found')
            return MagicMock(ok=True, status_code=200)

        with patch('apps.home.drive_service.requests.patch', side_effect=trash_response) as remote_trash:
            first = self.client.post(url).json()
        self.assertEqual(remote_trash.call_count, 2)
        self.assertEqual(first['deleted_count'], 1)
        self.assertEqual(first['deleted_file_ids'], [confirmed.pk])
        self.assertEqual(first['freed_mb'], 2)
        self.assertEqual(first['trashed_count'], 1)
        self.assertEqual(first['total'], 1)
        self.assertEqual(len(first['drive_errors']), 1)
        self.assertFalse(session.media_files.filter(pk=confirmed.pk).exists())
        self.assertTrue(session.media_files.filter(pk=retained.pk).exists())
        self.assertTrue(session.swipe_decisions.filter(pk=decision.pk).exists())

        with patch('apps.home.drive_service.requests.patch', return_value=MagicMock(ok=True, status_code=200)) as remote_trash:
            second = self.client.post(url).json()
        remote_trash.assert_called_once()
        self.assertTrue(remote_trash.call_args.args[0].endswith('/shared-file'))
        self.assertEqual(second['deleted_count'], 1)
        self.assertEqual(second['freed_mb'], 3)
        self.assertEqual(second['drive_errors'], [])
        self.assertFalse(session.media_files.exists())

    def test_create_session_from_google_drive_and_preview_and_finalize_trash(self):
        conn = DriveConnection.objects.create(
            user=self.user,
            provider='google_drive',
            access_token='valid-token',
            refresh_token='refresh-123',
            token_expiry=timezone.now() + timedelta(hours=1),
            is_active=True,
        )

        mock_files_resp = MagicMock(ok=True, status_code=200)
        mock_files_resp.json.return_value = {
            'files': [
                {
                    'id': 'gd-file-1',
                    'name': 'beach.jpg',
                    'mimeType': 'image/jpeg',
                    'size': str(3 * 1024 * 1024),
                    'imageMediaMetadata': {'width': 1920, 'height': 1080, 'time': '2026:07:01 12:30:00'},
                    'createdTime': '2026-07-01T12:30:00Z',
                    'thumbnailLink': 'https://lh3.googleusercontent.com/thumb1',
                },
                {
                    'id': 'gd-file-2',
                    'name': 'blurry.jpg',
                    'mimeType': 'image/jpeg',
                    'size': str(2 * 1024 * 1024),
                    'imageMediaMetadata': {'width': 1200, 'height': 900},
                    'createdTime': '2026-07-01T12:31:00Z',
                },
            ]
        }

        with patch('apps.home.drive_service.requests.get', return_value=mock_files_resp):
            create_resp = self.client.post(
                reverse('create_session'),
                {
                    'source': 'google_drive',
                    'drive_folder_id': 'fld-1',
                    'drive_folder_name': 'Vacation 2026',
                },
            )

        session = CullSession.objects.get(user=self.user, folder_id='fld-1')
        self.assertRedirects(create_resp, reverse('session_detail', args=[session.id]))
        self.assertEqual(session.folder_name, 'Vacation 2026')
        self.assertEqual(session.total_files, 2)

        detail_resp = self.client.get(reverse('session_detail', args=[session.id]))
        photos = detail_resp.context['session_data']['photos']
        self.assertEqual(len(photos), 2)
        self.assertTrue(photos[0]['src'].startswith('/drive/file/'))

        mf_trash = MediaFile.objects.get(drive_file_id='gd-file-2')
        mock_preview = MagicMock(ok=True, status_code=200, content=b'jpeg-bytes', headers={'Content-Type': 'image/jpeg'})
        with patch('apps.home.drive_service.requests.get', return_value=mock_preview):
            preview_resp = self.client.get(reverse('drive_file_preview', args=[mf_trash.id]))
        self.assertEqual(preview_resp.status_code, 200)
        self.assertEqual(preview_resp.content, b'jpeg-bytes')

        self.client.force_login(self.other)
        forbidden_preview = self.client.get(reverse('drive_file_preview', args=[mf_trash.id]))
        self.assertEqual(forbidden_preview.status_code, 404)

        self.client.force_login(self.user)
        SwipeDecision.objects.create(media_file=mf_trash, session=session, user=self.user, decision='trash')
        mock_patch = MagicMock(ok=True, status_code=200)
        with patch('apps.home.drive_service.requests.patch', return_value=mock_patch) as patch_call:
            fin_resp = self.client.post(reverse('finalize_session', args=[session.id]))

        self.assertEqual(fin_resp.status_code, 200)
        fin_data = fin_resp.json()
        self.assertTrue(fin_data['drive_synced'])
        self.assertEqual(fin_data['deleted_count'], 1)
        self.assertEqual(fin_data['drive_errors'], [])
        patch_call.assert_called_once()
        self.assertIn('gd-file-2', patch_call.call_args.args[0])
        self.assertEqual(patch_call.call_args.kwargs['json'], {'trashed': True})
        self.assertFalse(MediaFile.objects.filter(pk=mf_trash.id).exists())

        disc_resp = self.client.post(reverse('google_drive_disconnect'))
        self.assertRedirects(disc_resp, reverse('home'))
        conn.refresh_from_db()
        self.assertFalse(conn.is_active)
        self.assertEqual(conn.access_token, '')

    def test_drive_file_preview_uses_resized_thumbnail_and_falls_back_to_media(self):
        conn = DriveConnection.objects.create(
            user=self.user,
            provider='google_drive',
            access_token='valid-token',
            refresh_token='refresh-token',
            token_expiry=timezone.now() + timedelta(hours=1),
            is_active=True,
        )
        session = CullSession.objects.create(
            user=self.user,
            drive_connection=conn,
            folder_id='fld-thumb',
            folder_name='Thumb Test',
        )
        mf = MediaFile.objects.create(
            session=session,
            drive_file_id='gd-photo-1',
            file_name='sunset.jpg',
            thumbnail_url='https://lh3.googleusercontent.com/abc123=s220',
        )

        # Serialized session data exposes both src and lightweight thumb_src
        detail_resp = self.client.get(reverse('session_detail', args=[session.id]))
        photo = detail_resp.context['session_data']['photos'][0]
        self.assertEqual(photo['src'], reverse('drive_file_preview', args=[mf.id]))
        self.assertEqual(photo['thumb_src'], f"{reverse('drive_file_preview', args=[mf.id])}?size=thumb")

        # ?size=thumb requests =s240 and caches for 1 hour
        mock_thumb = MagicMock(ok=True, status_code=200, content=b'thumb-bytes', headers={'Content-Type': 'image/jpeg'})
        with patch('apps.home.drive_service.requests.get', return_value=mock_thumb) as get_mock:
            resp = self.client.get(reverse('drive_file_preview', args=[mf.id]), {'size': 'thumb'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b'thumb-bytes')
        self.assertEqual(resp['Cache-Control'], 'private, max-age=3600')
        self.assertTrue(get_mock.call_args.args[0].endswith('=s240'))

        # Default preview requests =s1600
        mock_prev = MagicMock(ok=True, status_code=200, content=b'prev-bytes', headers={'Content-Type': 'image/jpeg'})
        with patch('apps.home.drive_service.requests.get', return_value=mock_prev) as get_mock:
            resp = self.client.get(reverse('drive_file_preview', args=[mf.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(get_mock.call_args.args[0].endswith('=s1600'))

        # Expired thumbnail attempts metadata refresh and falls back to alt=media if none available
        expired = MagicMock(ok=False, status_code=404, content=b'', headers={})
        no_thumb_meta = MagicMock(ok=True, status_code=200, json=lambda: {})
        full_media = MagicMock(ok=True, status_code=200, content=b'raw-bytes', headers={'Content-Type': 'image/jpeg'})
        with patch('apps.home.drive_service.requests.get', side_effect=[expired, no_thumb_meta, full_media]) as get_mock:
            resp = self.client.get(reverse('drive_file_preview', args=[mf.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b'raw-bytes')
        self.assertEqual(get_mock.call_count, 3)
        self.assertEqual(get_mock.call_args_list[2].kwargs['params'], {'alt': 'media'})

        # Missing thumbnail_url self-heals via metadata lookup and persists the fresh thumbnailLink
        mf.thumbnail_url = ''
        mf.save(update_fields=['thumbnail_url'])
        fresh_meta = MagicMock(
            ok=True, status_code=200,
            json=lambda: {'thumbnailLink': 'https://lh3.googleusercontent.com/healed=s220'},
        )
        healed_thumb = MagicMock(ok=True, status_code=200, content=b'healed-bytes', headers={'Content-Type': 'image/jpeg'})
        with patch('apps.home.drive_service.requests.get', side_effect=[fresh_meta, healed_thumb]) as get_mock:
            resp = self.client.get(reverse('drive_file_preview', args=[mf.id]), {'size': 'thumb'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b'healed-bytes')
        self.assertTrue(get_mock.call_args_list[1].args[0].endswith('healed=s240'))
        mf.refresh_from_db()
        self.assertEqual(mf.thumbnail_url, 'https://lh3.googleusercontent.com/healed=s220')

    def test_create_drive_folder_and_finalize_move_to_folder(self):
        conn = DriveConnection.objects.create(
            user=self.user,
            provider='google_drive',
            access_token='valid-token',
            refresh_token='refresh-token',
            token_expiry=timezone.now() + timedelta(hours=1),
            is_active=True,
        )
        session = CullSession.objects.create(
            user=self.user,
            drive_connection=conn,
            folder_id='src-folder',
            folder_name='Trip 2026',
        )
        mf = MediaFile.objects.create(
            session=session,
            drive_file_id='gd-file-move-1',
            file_name='blurry.jpg',
            file_size_mb='4.50',
        )
        SwipeDecision.objects.create(
            media_file=mf, session=session, user=self.user, decision='trash'
        )

        # Reject empty folder name
        bad_name = self.client.post(reverse('google_drive_create_folder'), {'name': '   ', 'parent': ''})
        self.assertEqual(bad_name.status_code, 400)

        # Create a new folder inside My Drive
        mock_create = MagicMock(
            ok=True, status_code=200,
            json=lambda: {'id': 'new-folder-123', 'name': 'Rejects'},
        )
        with patch('apps.home.drive_service.requests.post', return_value=mock_create) as post_mock:
            create_resp = self.client.post(
                reverse('google_drive_create_folder'),
                {'name': 'Rejects', 'parent': ''},
            )
        self.assertEqual(create_resp.status_code, 200)
        folder = create_resp.json()['folder']
        self.assertEqual(folder['id'], 'new-folder-123')
        self.assertEqual(folder['name'], 'Rejects')
        self.assertEqual(post_mock.call_args.kwargs['json']['parents'], ['root'])

        # Reject tampered destination key on finalize move
        tampered = self.client.post(
            reverse('finalize_session', args=[session.id]),
            data=json.dumps({'action': 'move', 'destination_folder_key': 'bad-sig'}),
            content_type='application/json',
        )
        self.assertEqual(tampered.status_code, 400)

        # Move marked-red file into the newly created folder
        mock_parents = MagicMock(ok=True, status_code=200, json=lambda: {'parents': ['src-folder']})
        mock_move = MagicMock(ok=True, status_code=200, json=lambda: {'id': 'gd-file-move-1', 'parents': ['new-folder-123']})
        with patch('apps.home.drive_service.requests.get', return_value=mock_parents), \
             patch('apps.home.drive_service.requests.patch', return_value=mock_move) as patch_mock:
            fin_resp = self.client.post(
                reverse('finalize_session', args=[session.id]),
                data=json.dumps({
                    'action': 'move',
                    'destination_folder_key': folder['key'],
                    'destination_folder_name': 'Rejects',
                }),
                content_type='application/json',
            )
        self.assertEqual(fin_resp.status_code, 200)
        data = fin_resp.json()
        self.assertEqual(data['action'], 'move')
        self.assertEqual(data['destination_name'], 'Rejects')
        self.assertEqual(data['deleted_count'], 1)
        self.assertEqual(data['drive_errors'], [])
        self.assertEqual(patch_mock.call_args.kwargs['params']['addParents'], 'new-folder-123')
        self.assertEqual(patch_mock.call_args.kwargs['params']['removeParents'], 'src-folder')
        self.assertFalse(MediaFile.objects.filter(pk=mf.id).exists())
