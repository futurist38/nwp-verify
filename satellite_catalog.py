"""Publish GK2A and Himawari-9 image URLs and timestamps only. Never retrieve image bytes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import argparse
import json
import urllib.parse
import urllib.request

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
ORIGIN = 'https://www.weather.go.kr'
API = ORIGIN + '/w/wnuri-img/rest/sat/images/gk2a.do'
CHANNELS = {
    'rgb-cs': ('RGB 구름강조', 'rgb-cs_ko005lc_', '.thn.jpg'),
    'rgb-s-daynight': ('RGB 주야간합성', 'rgb-s-daynight_ko020lc_', '.png'),
    'ir105': ('적외 10.5 μm', 'ir105_ko020lc_', '.thn.png'),
}

JMA_ORIGIN = 'https://www.data.jma.go.jp'
HIMAWARI_AREA = 'jpn'
HIMAWARI_CHANNELS = {
    'h09-trm': ('트루컬러', 'trm'),
    'h09-snd': ('주야간합성', 'snd'),
    'h09-b13': ('적외 10.4 μm', 'b13'),
    'h09-b08': ('수증기', 'b08'),
    'h09-dms': ('황사', 'dms'),
}


def himawari_url(channel, utc_time):
    _, code = HIMAWARI_CHANNELS[channel]
    hhmm = utc_time.strftime('%H%M')
    stamp = utc_time.strftime('%Y%m%d%H%M')
    return f'{JMA_ORIGIN}/mscweb/data/himawari/img/{HIMAWARI_AREA}/{HIMAWARI_AREA}_{code}_{hhmm}.jpg?v={stamp}'


def _head_last_modified(url, timeout=10):
    req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': 'nwp-verify-sat/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        lm = response.headers.get('Last-Modified')
        if not lm:
            return None
        parsed = parsedate_to_datetime(lm)
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def fetch_himawari_latest(now, head_fn=_head_last_modified, probe_channel='h09-b13'):
    """Discover the latest genuinely fresh Himawari-9 10-min slot via Last-Modified.

    JMA MSC URLs use a 24-hour HHMM ring buffer, so an unpublished slot returns
    HTTP 200 with yesterday's Last-Modified. Only accept slots whose Last-Modified
    falls within [slot, slot + 90m].
    """
    base = now.astimezone(UTC).replace(second=0, microsecond=0)
    base = base - timedelta(minutes=base.minute % 10)
    for offset in range(10, 121, 10):
        slot = base - timedelta(minutes=offset)
        url = himawari_url(probe_channel, slot).split('?', 1)[0]
        try:
            lm = head_fn(url)
        except Exception:
            continue
        if lm is not None and slot <= lm <= slot + timedelta(minutes=90):
            return slot
    return None


def fetch_himawari_channel(channel, now, head_fn=_head_last_modified):
    latest = fetch_himawari_latest(now, head_fn=head_fn, probe_channel=channel)
    if latest is None:
        raise ValueError(f'No fresh Himawari-9 frame for {channel}')
    return build_himawari_frames(channel, latest)


def build_himawari_frames(channel, latest_utc):
    if latest_utc is None or channel not in HIMAWARI_CHANNELS:
        return []
    return [
        {'time': (latest_utc - timedelta(minutes=10 * i)).isoformat(),
         'url': himawari_url(channel, latest_utc - timedelta(minutes=10 * i))}
        for i in range(36, -1, -1)
    ]


def normalize(rows, channel, now):
    _, prefix, suffix = CHANNELS[channel]
    frames = {}
    for row in rows:
        try:
            tm = datetime.strptime(row['tm'], '%Y%m%d%H%M').replace(tzinfo=KST).astimezone(UTC)
            path = '/w/repositary/image/sat/gk2a/KO/gk2a_ami_le1b_' + prefix + tm.strftime('%Y%m%d%H%M') + suffix
            if tm.minute % 2 or not now - timedelta(hours=6) <= tm <= now:
                continue
            if row['url'] not in (path, ORIGIN + path):
                continue
            frames[tm.isoformat()] = {'time': tm.isoformat(), 'url': ORIGIN + path}
        except (KeyError, TypeError, ValueError):
            continue
    return [frames[t] for t in sorted(frames)]


def fetch_channel(channel, now):
    query = urllib.parse.urlencode(dict(mapType='img', area='ko020lc', data=channel, tm='', itv='0.5', leaflet='0', kmap='0'))
    with urllib.request.urlopen(API + '?' + query, timeout=15) as response:
        if 'json' not in response.headers.get('Content-Type', ''):
            raise ValueError('Expected image metadata JSON')
        payload = response.read(256_001)
        if len(payload) > 256_000:
            raise ValueError('Unexpected metadata size')
    rows = json.loads(payload)
    if not isinstance(rows, list):
        raise ValueError('Expected frame list')
    frames = normalize(rows, channel, now)
    if not frames:
        raise ValueError('No recent valid image URLs')
    return frames


def export(site_dir, fetcher=fetch_channel, now=None, himawari_fetcher=None):
    now = now or datetime.now(UTC)
    target = Path(site_dir) / 'satellite.json'
    try:
        previous = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        previous = {}
    result = {'version': 1, 'channels': {}}
    cutoff = (now - timedelta(hours=6)).isoformat()
    with ThreadPoolExecutor(max_workers=8) as pool:
        pending = {channel: pool.submit(fetcher, channel, now) for channel in CHANNELS}
        h09_pending = {}
        h09_fn = himawari_fetcher if himawari_fetcher is not None else (fetch_himawari_channel if fetcher is fetch_channel else None)
        if h09_fn is not None:
            h09_pending = {ch: pool.submit(h09_fn, ch, now) for ch in HIMAWARI_CHANNELS}
        for channel, (label, _, _) in CHANNELS.items():
            old = previous.get('channels', {}).get(channel, {})
            frames = {r['time']: r for r in old.get('frames', []) if isinstance(r, dict) and isinstance(r.get('time'), str) and cutoff <= r['time'] <= now.isoformat()}
            checked = old.get('checked_at')
            try:
                incoming = pending[channel].result()
                frames.update({r['time']: r for r in incoming})
                checked = now.isoformat()
            except Exception as error:
                print(f'[satellite] {channel}: metadata unavailable ({type(error).__name__}); keeping prior URLs')
            result['channels'][channel] = dict(label=label, checked_at=checked, frames=[frames[t] for t in sorted(frames)][-181:])
        for channel, (label, _) in HIMAWARI_CHANNELS.items():
            if channel not in h09_pending:
                continue
            old = previous.get('channels', {}).get(channel, {})
            frames = {r['time']: r for r in old.get('frames', []) if isinstance(r, dict) and isinstance(r.get('time'), str) and cutoff <= r['time'] <= now.isoformat()}
            checked = old.get('checked_at')
            try:
                incoming = h09_pending[channel].result()
                frames.update({r['time']: r for r in incoming if cutoff <= r['time'] <= now.isoformat()})
                checked = now.isoformat()
            except Exception as error:
                print(f'[satellite] {channel}: metadata unavailable ({type(error).__name__}); keeping prior URLs')
            result['channels'][channel] = dict(label=label, checked_at=checked, frames=[frames[t] for t in sorted(frames)][-37:])
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix('.json.tmp')
    temp.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(target)
    print(f'[satellite] metadata only: {target.stat().st_size:,} bytes; no image downloads')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site-dir', default='site_build')
    export(parser.parse_args().site_dir)
