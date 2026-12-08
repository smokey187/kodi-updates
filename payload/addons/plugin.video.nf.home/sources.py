# plugin.video.nf.home - torrent sources straight from Torrentio (the site Burst searches), with Burst's rules.
# Used by switch.py ("Other Source" panel), default.py (?play=... fast Play) and service.py (prefetch on the
# info page). claude 20261208. Keep imports light: this runs in a fresh Python on every Play.
import json, os, re, time
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import xbmc, xbmcaddon, xbmcgui, xbmcvfs

PROFILE = xbmcvfs.translatePath('special://profile/addon_data/plugin.video.nf.home/')
CACHE = os.path.join(PROFILE, 'sources_cache.json')
TTL = 20 * 60
TORRENTIO = 'https://torrentio.strem.fun/language=english|sort=qualitysize|qualityfilter=scr,cam/stream/%s.json'
TMDB_IDS = 'https://api.themoviedb.org/3/%s/%s/external_ids?api_key=%s'
MIN_SEEDS = 15
SEEDS_4K = 25           # same as the Burst 4K rule (burst.py SEEDS_4K); user wants 4K kept
CAP_4K = {'movie': 10.0, 'show': 2.5}
RES_ORDER = {'4k': 0, '2160p': 0, '1440p': 1, '1080p': 2, '720p': 3, '576p': 4, '480p': 5}
PACK = re.compile(r'collection|trilogy|duology|quadrilogy|anthology|saga|\bpack\b|\b(?:19|20)\d\d\s*-\s*(?:19|20)\d\d\b|\b\d+\s*(?:movies|films)\b', re.I)
UNSAFE = re.compile(r'\.(?:exe|rar|zip|lnk|scr|bat|msi)\b|password|codec\s*pack', re.I)
GB_FLAG = '\U0001F1EC\U0001F1E7'
FLAG = re.compile('[\U0001F1E6-\U0001F1FF]{2}')


def log(msg):
    xbmc.log('[nf.home sources] %s' % msg, xbmc.LOGINFO)


def http_json(url, timeout=10):
    return json.loads(urlopen(Request(url, headers={'User-Agent': 'Kodi'}), timeout=timeout).read().decode('utf-8'))


def _load():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save(data):
    now = time.time()
    data = {k: v for k, v in data.items() if k == 'ids' or now - v.get('t', 0) < TTL}  # imdb ids never expire
    tmp = CACHE + '.%d' % os.getpid()
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.replace(tmp, CACHE)


def imdb_id(kind, tmdb):
    ids = _load().get('ids', {})
    key = '%s/%s' % (kind, tmdb)
    if key in ids:
        return ids[key]
    th = xbmcaddon.Addon('plugin.video.themoviedb.helper').getAddonInfo('path')
    import sys
    sys.path.insert(0, os.path.join(th, 'resources'))
    from tmdbhelper.lib.api.api_keys.tmdb import API_KEY
    imdb = http_json(TMDB_IDS % ('movie' if kind == 'movie' else 'tv', tmdb, API_KEY)).get('imdb_id') or ''
    if imdb:
        data = _load()
        data.setdefault('ids', {})[key] = imdb
        _save(data)
    return imdb


def streams(kind, tmdb, season=None, episode=None, imdb=''):
    """Raw Torrentio streams, cached 20 minutes (prefetched when the info page opens)."""
    key = 'streams:%s/%s/%s/%s' % (kind, tmdb, season, episode)
    hit = _load().get(key)
    if hit and time.time() - hit['t'] < TTL:
        return hit['d']
    imdb = imdb if imdb.startswith('tt') else imdb_id(kind, tmdb)
    if not imdb:
        return []
    sid = 'movie/%s' % imdb if kind == 'movie' else 'series/%s:%s:%s' % (imdb, season, episode)
    t0 = time.time()
    d = http_json(TORRENTIO % sid).get('streams', [])
    log('torrentio %s: %d streams in %.1fs' % (sid, len(d), time.time() - t0))
    data = _load()
    data[key] = {'t': time.time(), 'd': d}
    _save(data)
    return d


def burst_rules():
    b = xbmcaddon.Addon('script.elementum.burst')
    block = [k for k in re.split(r',\s?', (b.getSetting('block') or '').strip().lower()) if k] \
        if b.getSetting('additional_filters') == 'true' else []
    rx = re.compile(r'\W+(' + '|'.join('(?:%s)' % k for k in block) + r')\W+') if block else None

    def num(sid, default):
        try:
            return float(b.getSetting(sid)) or default
        except ValueError:
            return default
    return rx, num('max_size_movies', 10), num('max_size_episodes', 5)


def candidates(kind, raw, english_only=True, auto=True):
    """Torrentio streams -> filtered dicts sorted like Elementum 'by resolution' (4K first, then seeds).
    auto: also apply the 4K rule (the manual list shows every 4K with enough seeds)."""
    block, max_movie, max_ep = burst_rules()
    max_gb = max_movie if kind == 'movie' else max_ep
    out = []
    for s in raw:
        title = s.get('title', '')
        name = title.split('\n')[0]
        fname = (s.get('behaviorHints') or {}).get('filename', '')
        res = s.get('name', '').split('\n')[-1].split(' ')[0].lower()
        m = re.search(r'👤\s*(\d+)', title)
        seeds = int(m.group(1)) if m else 0
        m = re.search(r'💾\s*([\d.]+)\s*(GB|MB)', title)
        gb = (float(m.group(1)) / (1024 if m.group(2) == 'MB' else 1)) if m else 0.0
        if res not in RES_ORDER or seeds < MIN_SEEDS or not gb or gb > max_gb:
            continue
        if auto and RES_ORDER[res] == 0 and (seeds < SEEDS_4K or gb > CAP_4K.get(kind, 10.0)):
            continue
        low = ' %s %s ' % (name.lower(), fname.lower())
        if (block and block.search(low)) or UNSAFE.search(low) or (kind == 'movie' and PACK.search(name)):
            continue
        # Torrentio lists audio languages as flags on the line after the seeds line: English only
        at = title.find('👤')
        rest = title[at:].split('\n', 1)[1] if at >= 0 and '\n' in title[at:] else ''
        en = not any(f != GB_FLAG for f in FLAG.findall(rest))
        if english_only and not en:
            continue
        tag = ((s.get('behaviorHints') or {}).get('bingeGroup') or '').upper() + ' ' + name.upper()
        src = 'WEB' if 'WEB' in tag else ('Blu-ray' if 'BLURAY' in tag or 'BLU-RAY' in tag or 'BDRIP' in tag else '')
        out.append({'hash': s['infoHash'].lower(), 'idx': s.get('fileIdx', 0), 'name': name, 'res': res,
                    'seeds': seeds, 'gb': gb, 'src': src, 'en': en,
                    'trackers': [t[8:] for t in s.get('sources', []) if t.startswith('tracker:')][:8]})
    out.sort(key=lambda x: (RES_ORDER[x['res']], -x['seeds']))
    return out


def best(kind, tmdb, season=None, episode=None, imdb=''):
    """The automatic pick, or None (then the caller falls back to Elementum's own search)."""
    # highest resolution first (4K stays, like Burst); inside it English-only audio first, then seeds
    c = candidates(kind, streams(kind, tmdb, season, episode, imdb), english_only=False)
    # claude 20261208: English-only beats more seeds only when it has 100+ (a 55-seed pick was a dead magnet)
    c.sort(key=lambda x: (RES_ORDER[x['res']], not (x['en'] and x['seeds'] >= 100), -x['seeds']))
    bad = set(bad_hashes())  # claude 20261208: magnets that never resolved this session (service.py retries)
    c = [x for x in c if x['hash'] not in bad]
    return c[0] if c else None


def bad_hashes():
    try:
        return json.loads(xbmcgui.Window(10000).getProperty('NF.BadHashes') or '[]')
    except ValueError:
        return []


def remember(kind, tmdb, season=None, episode=None, x=None):
    """What we hand to Elementum. Once it plays, Kodi only reports the stream URL (127.0.0.1:65220/files/...),
    so switch.py and the audio check read the title from here. service.py clears it when playback ends.
    NF.SourceSize: shown on the pause screen (DialogSeekBar quality line)."""
    home = xbmcgui.Window(10000)
    home.setProperty('NF.Playing', json.dumps([kind, str(tmdb), season, episode]))
    home.setProperty('NF.SourceSize', ' · '.join(p for p in ((x or {}).get('src'), '%.1f GB' % x['gb'] if x else '') if p))
    if x:  # claude 20261208: versions already played for this title, kept in the Other Source list (until restart)
        key, done = home.getProperty('NF.Playing'), played()
        done = [p for p in done if p['hash'] != x['hash']] if home.getProperty('NF.PlayedKey') == key else []
        home.setProperty('NF.PlayedKey', key)
        home.setProperty('NF.Played', json.dumps(done + [x]))


def played():
    try:
        return json.loads(xbmcgui.Window(10000).getProperty('NF.Played') or '[]')
    except ValueError:
        return []


def remembered():
    try:
        return tuple(json.loads(xbmcgui.Window(10000).getProperty('NF.Playing')))
    except ValueError:
        return None


def play_url(kind, tmdb, season, episode, x, resume='never'):
    """resume 'never': Elementum starts without its own resume question (claude 20261208: 'false' still made it
    ask after buffering); nf.home asks at the click and service.py seeks (NF.ResumeAt)."""
    magnet = 'magnet:?xt=urn:btih:%s&dn=%s' % (x['hash'], quote(x['name'])) + \
        ''.join('&tr=' + quote(t, safe='') for t in x['trackers'])
    q = {'uri': magnet, 'index': x['idx'], 'doresume': resume, 'skip_file_dialog': 'true'}
    if kind == 'movie':
        q.update(type='movie', tmdb=tmdb)
    else:
        q.update(type='episode', show=tmdb, season=season, episode=episode)
    return 'plugin://plugin.video.elementum/play?' + urlencode(q)
