"""Bounded read-only requests to the fixed website; access codes are never saved."""
import json
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .bundles import MAX_ARCHIVE

BASE_URL = 'https://avestudio.ro/api/photo-desk/'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(action, payload):
    if not isinstance(payload, dict):
        raise ValueError('Choose valid website import options.')
    code = payload.get('code')
    if not isinstance(code, str) or not code or len(code) > 4000 or any(c.isspace() for c in code):
        raise ValueError('Paste a temporary access code from avestudio.ro admin.')
    data = {}
    if action == 'export':
        identifiers = payload.get('class_ids')
        if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100 or not all(isinstance(value, str) for value in identifiers) or len(set(identifiers)) != len(identifiers):
            raise ValueError('Choose between 1 and 100 classrooms.')
        try:
            for value in identifiers:
                uuid.UUID(value)
        except ValueError:
            raise ValueError('Choose valid website classrooms.')
        data['class_ids'] = identifiers
    elif action != 'catalog':
        raise ValueError('Unknown website request.')
    req = Request(BASE_URL + action + '/', data=json.dumps(data).encode(),
                  headers={'Authorization': 'Bearer ' + code, 'Content-Type': 'application/json',
                           'User-Agent': 'AVEPhotoDesk/1.0 (+https://avestudio.ro)'})
    try:
        return build_opener(NoRedirect()).open(req, timeout=90)
    except HTTPError as error:
        if error.code == 403:
            raise ValueError('The access code expired or lacks staff export permissions. Create a new code in admin.')
        if error.code == 404:
            raise ValueError('The website import connection needs its backend update deployed. ZIP import is available now.')
        raise ValueError('The website could not prepare this export. Check the selected classrooms and try again.')
    except (URLError, TimeoutError, OSError):
        raise ValueError('Cannot reach avestudio.ro. Check your connection and try again, or use a downloaded ZIP.')


def catalog(payload):
    with request('catalog', payload) as response:
        content = response.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise ValueError('The website returned an unexpectedly large classroom list.')
    result = json.loads(content)
    if not isinstance(result, dict) or not isinstance(result.get('classes'), list):
        raise ValueError('The website returned an invalid classroom list.')
    return result


def download(payload, stream):
    size = 0
    with request('export', payload) as response:
        while block := response.read(1024 * 1024):
            size += len(block)
            if size > MAX_ARCHIVE:
                raise ValueError('Choose fewer classrooms; their export exceeds 1 GiB.')
            stream.write(block)
    stream.seek(0)
    return size
