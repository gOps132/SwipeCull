from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import MediaFile

GOOGLE_AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GOOGLE_DRIVE_FILES_URL = 'https://www.googleapis.com/drive/v3/files'
REQUEST_TIMEOUT = 15


class DriveAPIError(Exception):
    """Raised when Google OAuth or Drive API returns an error."""


def is_google_oauth_configured():
    """Return True when Google OAuth client credentials are present."""
    return bool(getattr(settings, 'GOOGLE_CLIENT_ID', '') and getattr(settings, 'GOOGLE_CLIENT_SECRET', ''))


def is_real_connection(connection):
    """Return True if the DriveConnection holds an active non-demo OAuth token."""
    return bool(
        connection
        and connection.is_active
        and connection.provider == 'google_drive'
        and connection.access_token
        and connection.access_token not in ('demo', 'demo-token')
    )


def build_auth_url(redirect_uri, state):
    """Build the Google OAuth2 consent screen URL for Drive access."""
    params = {
        'client_id': settings.GOOGLE_CLIENT_ID,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': ' '.join(getattr(settings, 'GOOGLE_DRIVE_SCOPES', ['https://www.googleapis.com/auth/drive'])),
        'access_type': 'offline',
        'prompt': 'consent',
        'state': state,
    }
    return f'{GOOGLE_AUTH_URL}?{urlencode(params)}'


def exchange_code_for_tokens(code, redirect_uri):
    """Exchange an authorization code for access and refresh tokens."""
    resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            'code': code,
            'client_id': settings.GOOGLE_CLIENT_ID,
            'client_secret': settings.GOOGLE_CLIENT_SECRET,
            'redirect_uri': redirect_uri,
            'grant_type': 'authorization_code',
        },
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok:
        raise DriveAPIError(f'Token exchange failed ({resp.status_code}): {resp.text}')
    return resp.json()


def refresh_access_token(connection):
    """Refresh an expired Google Drive access token using its refresh_token."""
    if not connection.refresh_token:
        raise DriveAPIError('Google Drive session expired and no refresh token is available. Please reconnect.')

    resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            'client_id': settings.GOOGLE_CLIENT_ID,
            'client_secret': settings.GOOGLE_CLIENT_SECRET,
            'refresh_token': connection.refresh_token,
            'grant_type': 'refresh_token',
        },
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok:
        raise DriveAPIError(f'Token refresh failed ({resp.status_code}): {resp.text}')

    data = resp.json()
    connection.access_token = data['access_token']
    expires_in = int(data.get('expires_in', 3600))
    connection.token_expiry = timezone.now() + timedelta(seconds=expires_in)
    connection.save(update_fields=['access_token', 'token_expiry'])
    return connection.access_token


def ensure_valid_access_token(connection):
    """Return a valid access token, refreshing it if expired or near expiry."""
    if not is_real_connection(connection):
        raise DriveAPIError('Google Drive is not connected.')

    if connection.token_expiry and connection.token_expiry <= timezone.now() + timedelta(seconds=60):
        return refresh_access_token(connection)
    return connection.access_token


def _drive_headers(connection):
    token = ensure_valid_access_token(connection)
    return {'Authorization': f'Bearer {token}'}


def list_drive_folders(connection, page_size=50):
    """List folders in the user's Google Drive, including My Drive root."""
    params = {
        'q': "mimeType = 'application/vnd.google-apps.folder' and trashed = false",
        'fields': 'files(id, name, modifiedTime)',
        'orderBy': 'modifiedTime desc',
        'pageSize': page_size,
    }
    resp = requests.get(
        GOOGLE_DRIVE_FILES_URL,
        headers=_drive_headers(connection),
        params=params,
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok:
        raise DriveAPIError(f'Failed to list Drive folders ({resp.status_code}): {resp.text}')

    folders = [{'id': 'root', 'name': 'My Drive (Root)', 'modifiedTime': ''}]
    folders.extend(resp.json().get('files', []))
    return folders


FOLDER_MIME = 'application/vnd.google-apps.folder'


def valid_drive_id(value):
    return isinstance(value, str) and len(value) <= 255 and value.isascii() and value.replace('-', '').replace('_', '').isalnum()


def list_drive_children(connection, folder_id, page_token=None, *, folders_only=False):
    mime_filter = f"mimeType = '{FOLDER_MIME}'"
    if not folders_only:
        mime_filter = f"({mime_filter} or mimeType contains 'image/')"
    params = {
        'q': f"'{folder_id}' in parents and trashed = false and ({mime_filter})",
        'fields': 'nextPageToken,files(id,name,mimeType,thumbnailLink)',
        'orderBy': 'name' if folders_only else 'createdTime desc',
        'pageSize': 60,
        'corpora': 'user',
        'spaces': 'drive',
    }
    if page_token:
        params['pageToken'] = page_token
    try:
        response = requests.get(GOOGLE_DRIVE_FILES_URL, headers=_drive_headers(connection),
                                params=params, timeout=REQUEST_TIMEOUT)
        if not response.ok:
            raise DriveAPIError('Could not list this Google Drive folder.')
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise DriveAPIError('Could not list this Google Drive folder.') from exc
    files = [item for item in payload.get('files', []) if item['mimeType'] == FOLDER_MIME
             or (not folders_only and item['mimeType'].startswith('image/'))]
    return files, payload.get('nextPageToken')


def _parse_drive_datetime(raw_value):
    if not raw_value:
        return None
    parsed = parse_datetime(raw_value)
    if parsed is not None:
        return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed
    try:
        dt = datetime.strptime(raw_value, '%Y:%m:%d %H:%M:%S')
        return timezone.make_aware(dt)
    except ValueError:
        return None


def drive_photo_fields(item):
    meta = item.get('imageMediaMetadata') or {}
    size = int(item.get('size') or 0)
    return {
        'file_name': item.get('name', 'Untitled')[:255],
        'file_type': 'photo',
        'mime_type': item.get('mimeType', 'image/jpeg')[:100],
        'file_size_mb': Decimal(f'{size / (1024 * 1024):.2f}'),
        'width': meta.get('width'),
        'height': meta.get('height'),
        'taken_at': _parse_drive_datetime(meta.get('time')) or _parse_drive_datetime(item.get('createdTime')),
        'thumbnail_url': item.get('thumbnailLink') or '',
    }


def drive_photo_page(connection, folder_id, token):
    params = {
        'q': f"'{folder_id}' in parents and trashed = false and mimeType contains 'image/'",
        'fields': 'nextPageToken,files(id,name,mimeType,size,imageMediaMetadata(width,height,time),createdTime,thumbnailLink)',
        'orderBy': 'createdTime desc,name',
        'pageSize': 16,
        'corpora': 'user',
        'spaces': 'drive',
    }
    if token:
        params['pageToken'] = token
    try:
        response = requests.get(GOOGLE_DRIVE_FILES_URL, headers=_drive_headers(connection),
                                params=params, timeout=REQUEST_TIMEOUT)
        if not response.ok:
            raise DriveAPIError('Could not load more Drive photos.')
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise DriveAPIError('Could not load more Drive photos.') from exc
    photos = [(item['id'], drive_photo_fields(item)) for item in data.get('files', [])
              if item.get('mimeType', '').startswith('image/')]
    return photos, data.get('nextPageToken')


def sync_folder_files(connection, session, folder_id, max_files=100):
    """Fetch image files from a Google Drive folder and store them as MediaFile rows."""
    headers = _drive_headers(connection)
    safe_folder_id = folder_id.replace("'", "\\'")
    query = f"'{safe_folder_id}' in parents and trashed = false and mimeType contains 'image/'"

    synced_count = 0
    page_token = None

    while synced_count < max_files:
        params = {
            'q': query,
            'fields': (
                'nextPageToken, files(id, name, mimeType, size, '
                'imageMediaMetadata(width, height, time), createdTime, thumbnailLink)'
            ),
            'orderBy': 'createdTime desc',
            'pageSize': min(100, max_files - synced_count),
        }
        if page_token:
            params['pageToken'] = page_token

        resp = requests.get(GOOGLE_DRIVE_FILES_URL, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        if not resp.ok:
            raise DriveAPIError(f'Failed to list Drive files ({resp.status_code}): {resp.text}')

        payload = resp.json()
        files = payload.get('files', [])
        if not files:
            break

        for item in files:
            MediaFile.objects.update_or_create(session=session, drive_file_id=item['id'],
                                               defaults=drive_photo_fields(item))
            synced_count += 1

        page_token = payload.get('nextPageToken')
        if not page_token:
            break

    session.total_files = session.media_files.count()
    session.save(update_fields=['total_files'])
    return synced_count


import re
from urllib.parse import urlparse


THUMBNAIL_SIZE_PX = {
    'thumb': 240,
    'preview': 1600,
}


def _resize_drive_thumbnail_url(thumbnail_url, target_px):
    """Rewrite a Google Drive thumbnailLink size suffix safely for trusted Google hosts."""
    if not thumbnail_url or not thumbnail_url.startswith('https://'):
        return ''
    host = (urlparse(thumbnail_url).hostname or '').lower()
    if not (host.endswith('.googleusercontent.com') or host.endswith('.google.com')):
        return ''
    if re.search(r'=[swh]\d+(?:-[swh]\d+)*(?:-[a-z]+)?$', thumbnail_url):
        return re.sub(r'=[swh]\d+(?:-[swh]\d+)*(?:-[a-z]+)?$', f'=s{target_px}', thumbnail_url)
    return f'{thumbnail_url}=s{target_px}'


def _fetch_thumbnail_bytes(thumbnail_url, target_px, headers):
    """Fetch a resized Google Drive thumbnail image, trying signed URL directly then with OAuth headers."""
    resized_url = _resize_drive_thumbnail_url(thumbnail_url, target_px)
    if not resized_url:
        return None
    for req_headers in (None, headers):
        try:
            resp = requests.get(resized_url, headers=req_headers, timeout=REQUEST_TIMEOUT)
            if resp.ok and resp.content:
                return resp.content, resp.headers.get('Content-Type', 'image/jpeg')
            if resp.status_code not in (401, 403):
                break
        except requests.RequestException:
            break
    return None


def _lookup_drive_thumbnail_link(drive_file_id, headers):
    """Fetch a fresh thumbnailLink via a tiny metadata call when missing or expired."""
    try:
        resp = requests.get(
            f'{GOOGLE_DRIVE_FILES_URL}/{drive_file_id}',
            headers=headers,
            params={'fields': 'thumbnailLink'},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.ok:
            data = resp.json()
            if isinstance(data, dict):
                return data.get('thumbnailLink') or ''
    except (requests.RequestException, ValueError):
        pass
    return ''


def fetch_drive_file_preview(connection, drive_file_id, thumbnail_url='', size='preview', on_thumbnail_url=None):
    """Download a fast resized thumbnail or full image bytes from Google Drive."""
    headers = _drive_headers(connection)

    target_px = THUMBNAIL_SIZE_PX.get(size)
    if target_px:
        if thumbnail_url:
            thumb = _fetch_thumbnail_bytes(thumbnail_url, target_px, headers)
            if thumb:
                return thumb
        # Self-heal missing or expired thumbnailLink (e.g. older sessions) with a tiny metadata call
        fresh_link = _lookup_drive_thumbnail_link(drive_file_id, headers)
        if fresh_link and fresh_link != thumbnail_url:
            if on_thumbnail_url:
                on_thumbnail_url(fresh_link)
            thumb = _fetch_thumbnail_bytes(fresh_link, target_px, headers)
            if thumb:
                return thumb

    url = f'{GOOGLE_DRIVE_FILES_URL}/{drive_file_id}'
    resp = requests.get(
        url,
        headers=headers,
        params={'alt': 'media'},
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok:
        raise DriveAPIError(f'Failed to fetch file preview ({resp.status_code})')
    content_type = resp.headers.get('Content-Type', 'image/jpeg')
    return resp.content, content_type


def trash_drive_file(connection, drive_file_id):
    """Move a file to Google Drive Trash (recoverable by user in Drive)."""
    url = f'{GOOGLE_DRIVE_FILES_URL}/{drive_file_id}'
    try:
        resp = requests.patch(
            url,
            headers=_drive_headers(connection),
            json={'trashed': True},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise DriveAPIError('Could not confirm Google Drive cleanup. Please retry.') from exc
    if not resp.ok:
        raise DriveAPIError(f'Failed to trash Drive file {drive_file_id} ({resp.status_code}): {resp.text}')
    return True


def create_drive_folder(connection, name, parent_id='root'):
    """Create a new Google Drive folder inside parent_id and return its id and name."""
    clean_name = (name or '').strip()[:255]
    if not clean_name:
        raise DriveAPIError('Folder name cannot be empty.')
    try:
        resp = requests.post(
            GOOGLE_DRIVE_FILES_URL,
            headers=_drive_headers(connection),
            params={'fields': 'id,name'},
            json={
                'name': clean_name,
                'mimeType': FOLDER_MIME,
                'parents': [parent_id or 'root'],
            },
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise DriveAPIError('Could not create folder in Google Drive. Please retry.') from exc
    if not resp.ok:
        raise DriveAPIError(f'Failed to create Drive folder ({resp.status_code}): {resp.text}')
    data = resp.json()
    return {'id': data['id'], 'name': data.get('name', clean_name)}


def move_drive_file(connection, drive_file_id, destination_folder_id):
    """Move a Google Drive file into destination_folder_id, removing its previous parents."""
    headers = _drive_headers(connection)
    url = f'{GOOGLE_DRIVE_FILES_URL}/{drive_file_id}'
    try:
        meta_resp = requests.get(
            url,
            headers=headers,
            params={'fields': 'parents'},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise DriveAPIError('Could not read file location in Google Drive. Please retry.') from exc
    if not meta_resp.ok:
        raise DriveAPIError(f'Failed to inspect Drive file {drive_file_id} ({meta_resp.status_code}): {meta_resp.text}')

    current_parents = meta_resp.json().get('parents') or []
    remove_parents = ','.join(p for p in current_parents if p != destination_folder_id)
    params = {'addParents': destination_folder_id, 'fields': 'id,parents'}
    if remove_parents:
        params['removeParents'] = remove_parents

    try:
        resp = requests.patch(
            url,
            headers=headers,
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise DriveAPIError('Could not move file in Google Drive. Please retry.') from exc
    if not resp.ok:
        raise DriveAPIError(f'Failed to move Drive file {drive_file_id} ({resp.status_code}): {resp.text}')
    return True
