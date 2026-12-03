"""Connector boundaries without network access or real staff codes."""
from io import BytesIO
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError

from . import website


class WebsiteTests(unittest.TestCase):
    def test_destination_is_fixed_and_access_code_is_in_header_only(self):
        with patch.object(website, 'build_opener') as build:
            website.request('catalog', {'code': 'synthetic-code', 'url': 'https://other.invalid'})
        req = build.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, website.BASE_URL + 'catalog/')
        self.assertEqual(req.get_header('Authorization'), 'Bearer synthetic-code')
        self.assertEqual(req.get_header('User-agent'), 'AVEPhotoDesk/1.0 (+https://avestudio.ro)')
        self.assertNotIn(b'synthetic-code', req.data)
        self.assertIsNone(website.NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_invalid_codes_and_classrooms_never_make_requests(self):
        with patch.object(website, 'build_opener') as build:
            for payload in ({}, {'code': 'line\nbreak'}, {'code': 'x' * 4001}, []):
                with self.assertRaises(ValueError):
                    website.request('catalog', payload)
            for identifiers in ([], ['wrong-id'], ['00000000-0000-0000-0000-000000000001'] * 2):
                with self.assertRaises(ValueError):
                    website.request('export', {'code': 'synthetic-code', 'class_ids': identifiers})
        build.assert_not_called()

    def test_expired_code_and_missing_backend_have_clear_errors_without_server_body(self):
        for status, expected in ((403, 'expired'), (404, 'deployed'), (500, 'could not')):
            with self.subTest(status=status), patch.object(website, 'build_opener') as build:
                build.return_value.open.side_effect = HTTPError(website.BASE_URL, status, 'Failure', {}, BytesIO(b'private server information'))
                with self.assertRaisesRegex(ValueError, expected) as error:
                    website.request('catalog', {'code': 'synthetic-code'})
                self.assertNotIn('private server information', str(error.exception))

    def test_download_size_is_bounded_and_catalog_is_validated(self):
        response = MagicMock()
        response.__enter__.return_value = BytesIO(b'123456789')
        with patch.object(website, 'request', return_value=response), patch.object(website, 'MAX_ARCHIVE', 8):
            with self.assertRaisesRegex(ValueError, 'fewer'):
                website.download({}, BytesIO())
        response.__enter__.return_value = BytesIO(b'{"classes": []}')
        with patch.object(website, 'request', return_value=response):
            self.assertEqual(website.catalog({}), {'classes': []})
