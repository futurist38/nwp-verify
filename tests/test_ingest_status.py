import unittest

from tools.ingest_status import classify


class Classification(unittest.TestCase):
    def test_complete_cached_forecasts(self):
        output = ('[예보변화] 2026111305: 재사용 97, 조회 0, 수신 0, 미완료 0지점, 0.07초\n'
                  '[예보변화] 2026111217: 재사용 97, 조회 0, 수신 0, 미완료 0지점, 0.07초')
        self.assertEqual(classify(0, output), ('success', None))

    def test_non_ingest_warnings(self):
        for output in ('DownloadWarning: Downloading: coastline.zip',
                       'DeprecationWarning: datetime.datetime.utcnow() is deprecated',
                       'UserWarning: plotting configuration\n[nowcast] 표출 → output',
                       'findfont: Failed to find font weight bold'):
            with self.subTest(output=output):
                self.assertEqual(classify(0, output), ('success', None))

    def test_missing_data_stays_partial(self):
        for output in ('미완료 1지점', '미완료 10지점\n미완료 0지점',
                       '캐시 미완료', '미완료 0지점\n[GFS] f024 수신 실패 (건너뜀)',
                       'Warning: 수신 실패'):
            with self.subTest(output=output):
                self.assertEqual(classify(0, output)[0], 'partial')

    def test_nonzero_exit_overrides_complete_output(self):
        for code in (1, 124):
            self.assertEqual(classify(code, '미완료 0지점')[0], 'failed')
        self.assertEqual(classify(124, '')[1], '시간초과')


class SecretRedaction(unittest.TestCase):
    def test_redacts_raw_and_url_encoded_kma_keys_without_mangling_normal_words(self):
        import argparse
        import contextlib
        import io
        import json
        import os
        import sys
        import tempfile
        from pathlib import Path
        from unittest import mock
        import sslfix
        import tools.ingest_status as ingest_status

        secret = 'AbC+dE/fG==123'
        encoded = 'AbC%2BdE%2FfG%3D%3D123'
        err_line = (
            f"HTTPSConnectionPool(host='apihub-pub.kma.go.kr', port=443): "
            f"Max retries exceeded with url: /api/typ01/url/kma_sfctm3.php?stn=108&authKey={encoded} "
            f"(Caused by ReadTimeoutError) [ASOS] 토큰 부족 행 2개 token check ok"
        )
        with mock.patch.dict(os.environ, {'KMA_AUTH_KEY': secret}, clear=False):
            scrubbed = sslfix.redact_secrets(err_line)
            self.assertNotIn(secret, scrubbed)
            self.assertNotIn(encoded, scrubbed)
            self.assertIn('authKey=***', scrubbed)
            self.assertIn('token check ok', scrubbed)

            sanitized = ingest_status.sanitize(err_line + f' raw={secret}')
            self.assertNotIn(secret, sanitized)
            self.assertNotIn(encoded, sanitized)
            self.assertIn('token check ok', sanitized)

            with tempfile.TemporaryDirectory() as td:
                buf = io.StringIO()
                args = argparse.Namespace(
                    source='asos', label='ASOS', issue='2026120715', kind='observation', timeout=10,
                    command=[sys.executable, '-c', f'import sys; print({err_line!r}); print("raw=" + {secret!r}); sys.exit(1)'],
                )
                with mock.patch.object(ingest_status, 'EVENT_DIR', Path(td)), contextlib.redirect_stdout(buf):
                    rc = ingest_status.run(args)
                self.assertEqual(rc, 1)
                stdout = buf.getvalue()
                self.assertNotIn(secret, stdout)
                self.assertNotIn(encoded, stdout)
                events = list(Path(td).glob('*.json'))
                self.assertEqual(len(events), 1)
                saved = json.loads(events[0].read_text(encoding='utf-8'))
                self.assertNotIn(secret, saved['detail'])
                self.assertNotIn(encoded, saved['detail'])


if __name__ == '__main__':
    unittest.main()
