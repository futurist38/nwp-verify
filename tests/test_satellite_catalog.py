import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from satellite_catalog import (
    normalize, export, CHANNELS, ORIGIN,
    HIMAWARI_CHANNELS, himawari_url, fetch_himawari_latest, build_himawari_frames,
)

NOW = datetime(2026, 10, 2, 0, 32, tzinfo=timezone.utc)

def row(channel, utc_time=NOW-timedelta(minutes=4)):
    _, prefix, suffix = CHANNELS[channel]
    return {'tm':(utc_time+timedelta(hours=9)).strftime('%Y%m%d%H%M'), 'url':'/w/repositary/image/sat/gk2a/KO/gk2a_ami_le1b_'+prefix+utc_time.strftime('%Y%m%d%H%M')+suffix}

class SatelliteCatalogTests(unittest.TestCase):
    def test_kst_and_utc_names_must_match(self):
        good=row('ir105',datetime(2026,10,1,15,2,tzinfo=timezone.utc))
        midnight=datetime(2026,10,1,15,10,tzinfo=timezone.utc)
        frames=normalize([good],'ir105',midnight)
        self.assertEqual(frames[0]['time'],'2026-10-01T15:02:00+00:00')
        wrong=dict(good,tm='202610020004')
        self.assertEqual(normalize([wrong],'ir105',midnight),[])

    def test_unexpected_urls_future_and_duplicates(self):
        good=row('rgb-cs')
        bad=dict(good,url='https://example.com/image.png')
        future=row('rgb-cs',NOW+timedelta(minutes=2))
        self.assertEqual(len(normalize([good,good,bad,future],'rgb-cs',NOW)),1)

    def test_failure_retains_timestamp_and_never_fetches_images(self):
        with tempfile.TemporaryDirectory() as directory:
            def good(channel,now): return normalize([row(channel)],channel,now)
            with patch('satellite_catalog.urllib.request.urlopen',side_effect=AssertionError('Unexpected network request')):
                initial=export(directory,fetcher=good,now=NOW)
                def fail(channel,now): raise TimeoutError()
                result=export(directory,fetcher=fail,now=NOW+timedelta(minutes=10))
            self.assertEqual(initial,result)
            self.assertEqual([p.name for p in Path(directory).iterdir()],['satellite.json'])
            self.assertLess(Path(directory,'satellite.json').stat().st_size,4000)
            self.assertEqual(json.loads(Path(directory,'satellite.json').read_text()),result)

    def test_expired_metadata_is_not_republished_as_current(self):
        with tempfile.TemporaryDirectory() as directory:
            export(directory,fetcher=lambda channel,now:normalize([row(channel)],channel,now),now=NOW)
            def fail(channel,now): raise TimeoutError()
            result=export(directory,fetcher=fail,now=NOW+timedelta(hours=7))
            self.assertTrue(all(not channel['frames'] for channel in result['channels'].values()))

    def test_himawari_rejects_stale_24h_ring_buffer_and_exports_fresh_frames(self):
        # At 00:32 UTC, 00:20 slot still has yesterday's Last-Modified; 00:10 slot is fresh.
        now = datetime(2026, 12, 27, 0, 32, tzinfo=timezone.utc)
        fresh_slot = datetime(2026, 12, 27, 0, 10, tzinfo=timezone.utc)

        def fake_head(url):
            if url.endswith('_0020.jpg'):
                return datetime(2026, 12, 26, 0, 33, tzinfo=timezone.utc)  # yesterday!
            if url.endswith('_0010.jpg'):
                return datetime(2026, 12, 27, 0, 23, tzinfo=timezone.utc)  # fresh (+13m)
            return None

        found = fetch_himawari_latest(now, head_fn=fake_head)
        self.assertEqual(found, fresh_slot)

        frames = build_himawari_frames('h09-trm', fresh_slot)
        self.assertEqual(len(frames), 37)
        self.assertEqual(frames[-1]['url'], himawari_url('h09-trm', fresh_slot))
        self.assertTrue(frames[-1]['url'].endswith('jpn_trm_0010.jpg?v=202612270010'))

        with tempfile.TemporaryDirectory() as directory:
            def gk2a_fail(_ch, _now): raise TimeoutError()
            res = export(directory, fetcher=gk2a_fail, now=now, himawari_fetcher=lambda ch, _n: build_himawari_frames(ch, fresh_slot))
            self.assertEqual(res['channels']['rgb-cs']['frames'], [])
            for ch in HIMAWARI_CHANNELS:
                self.assertGreater(len(res['channels'][ch]['frames']), 30)
                self.assertEqual(res['channels'][ch]['frames'][-1]['time'], fresh_slot.isoformat())

if __name__=='__main__': unittest.main()
