import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import energy_data as e


class Recovery(unittest.TestCase):
    def test_resume_failed_suwon_and_reuse_complete(self):
        day = dt.date(2026, 12, 7)
        def rows(a, b):
            return '# TM STN TA\n' + '\n'.join(
                f'20261207{i//60:02d}{i%60:02d} 119 {-4 if i==310 else 2}'
                for i in range(a,b))
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ENERGY_MINUTE_CACHE=root), patch('energy_data.time.sleep'):
            with patch.object(e,'request',return_value=rows(300,421)):
                with self.assertRaisesRegex(ValueError,'121/421'):
                    e.minute_minimum('수원',day)
            with patch.object(e,'request',side_effect=['',rows(180,300),rows(0,180)]) as req:
                self.assertEqual(e.minute_minimum('수원',day)[1],-4)
                self.assertEqual([c.args[1]['tm1'][-4:] for c in req.call_args_list],['0000','0300','0000'])
                self.assertEqual(e.minute_minimum('수원',day)[2]['retrievals'],0)

    def test_exact_issue_and_incomplete_fallback(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ENERGY_FORECAST_ARCHIVE=root):
            folder=Path(root)/'midfcst'
            folder.mkdir()
            path=folder/'2026120618.json'
            days={f'202612{n}':dict(min=-1,max=5) for n in range(11,17)}
            path.write_text(json.dumps({'서울':days}))
            args=('getMidTa','11B10101','2026120618')
            self.assertEqual(e.mid_item(*args)['taMin5'],-1)
            self.assertIsNone(e.archived_mid(*args[:2],'2026120518'))
            path.write_text('{}')
            item={'regId':args[1]}
            raw=json.dumps(dict(response=dict(header=dict(resultCode='00'),body=dict(items=dict(item=[item])))))
            with patch.object(e,'request',return_value=raw):
                self.assertEqual(e.mid_item(*args),item)

    def test_subdivides_timed_out_two_hour_window_into_30m_chunks(self):
        day = dt.date(2026, 12, 14)
        base = dt.datetime.combine(day, dt.time(0))

        def rows_for(tm1, tm2):
            out = ['#START7777', '# TM STN TA']
            for i in range(421):
                tm = (base + dt.timedelta(minutes=i)).strftime('%Y%m%d%H%M')
                if tm1 <= tm <= tm2:
                    out.append(f'{tm} 119 {-3.2 if i == 215 else 4.0}')
            out.append('#7777END')
            return '\n'.join(out)

        def fake_request(path, params):
            tm1, tm2 = params['tm1'], params['tm2']
            span = (dt.datetime.strptime(tm2, '%Y%m%d%H%M')
                    - dt.datetime.strptime(tm1, '%Y%m%d%H%M')).total_seconds() / 60
            # Simulate full 7h and 03:00-04:59 2h CGI queries timing out while <=30m chunks succeed.
            if span > 180 or (tm1.endswith('0300') and tm2.endswith('0459')):
                raise RuntimeError('KMA request failed: ' + path + ' (TimeoutError)')
            return rows_for(tm1, tm2)

        with tempfile.TemporaryDirectory() as root, \
             patch.dict(os.environ, ENERGY_MINUTE_CACHE=root), \
             patch('energy_data.time.sleep'), \
             patch.object(e, 'request', side_effect=fake_request):
            city, minimum, meta = e.minute_minimum('수원', day)
        self.assertEqual((city, minimum, meta['count'], meta['missing']), ('수원', -3.2, 421, 0))

    def test_confirmed_upstream_19m_gap_passes_while_unconfirmed_gap_fails(self):
        day = dt.date(2026, 12, 14)
        base = dt.datetime.combine(day, dt.time(0))
        gap = {(base + dt.timedelta(minutes=i)).strftime('%Y%m%d%H%M') for i in range(180, 199)}

        def build_payload(include_end):
            lines = ['#START7777', '# TM STN TA']
            for i in range(421):
                tm = (base + dt.timedelta(minutes=i)).strftime('%Y%m%d%H%M')
                if tm not in gap:
                    lines.append(f'{tm} 143 {7.1 if i == 310 else 7.2}')
            if include_end:
                lines.append('#7777END')
            return '\n'.join(lines)

        # Network timeout / truncated response without #7777END must NOT validate a 19-minute gap.
        with patch('energy_data.time.sleep'), \
             patch.object(e, 'request', side_effect=[build_payload(False)] + [RuntimeError('timeout')] * 10):
            with self.assertRaisesRegex(ValueError, r'대구 \(402/421;.*max_missing_run=19 min'):
                e.minute_minimum('대구', day)

        # Complete #7777END response confirming KMA itself lacks 03:00-03:18 validates 402/421 real points.
        empty_confirmed = '#START7777\n# TM STN TA\n#7777END'
        with patch('energy_data.time.sleep'), \
             patch.object(e, 'request', side_effect=[build_payload(True), empty_confirmed]) as req:
            city, minimum, meta = e.minute_minimum('대구', day)
        self.assertEqual((city, minimum, meta['count'], meta['longest_missing_minutes']), ('대구', 7.1, 402, 19))
        self.assertTrue(meta.get('upstream_gap_confirmed'))
        self.assertEqual(req.call_count, 2)

    def test_request_retries_fast_connect_error_rejects_typ01_json_and_hides_secret(self):
        secret = 'TopSecretAuthKeyValue123'
        with patch.dict(os.environ, KMA_AUTH_KEY=secret), patch('energy_data.time.sleep'):
            with patch.object(e, '_fetch_bytes', side_effect=[e._ConnectFailure('TimeoutError'), b'#START7777\n#7777END']) as fb:
                out = e.request('/api/typ01/cgi-bin/url/nph-aws2_min', {'stn': 108})
                self.assertIn('#7777END', out)
                self.assertEqual(fb.call_count, 2)
            with patch.object(e, '_fetch_bytes', return_value=b'{"result":{"status":500}}'):
                with self.assertRaises(RuntimeError) as ctx:
                    e.request('/api/typ01/cgi-bin/url/nph-aws2_min', {'stn': 108})
                self.assertNotIn(secret, str(ctx.exception))
                self.assertIn('API error JSON', str(ctx.exception))

    def test_fetch_radar_image_saves_png_without_name_error_or_secret_leak(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (600, 600), (240, 240, 240)).save(buf, format='PNG')
        secret = 'RadarSecretKey999'
        with tempfile.TemporaryDirectory() as td, \
             patch.dict(os.environ, KMA_AUTH_KEY=secret), \
             patch.object(e, '_fetch_bytes', return_value=buf.getvalue()):
            dest = Path(td) / 'radar.png'
            cutoff = dt.datetime(2026, 12, 14, 7, 0, tzinfo=e.KST)
            meta = e.fetch_radar_image(cutoff, dest)
            self.assertTrue(meta['available'])
            self.assertTrue(dest.exists())
            self.assertNotIn(secret, json.dumps(meta))

