# plugin.video.nf.home - IMDb ratings instead of TMDb ones (claude 20261209).
# IMDb's free title.ratings.tsv.gz (~9 MB, updated daily by IMDb) is downloaded once a week by service.py into
# imdb.db (sqlite, tconst -> rating, votes). TMDb ids are mapped to IMDb ids through TMDb /external_ids, kept
# for good in imdb_ids.json. Titles without an IMDb rating show no rating at all.
import gzip, json, os, sqlite3, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import xbmc
from lib import PROFILE, ROWS, TMDb, load_json, log

URL = 'https://datasets.imdbws.com/title.ratings.tsv.gz'
DB = os.path.join(PROFILE, 'imdb.db')
IDS = os.path.join(PROFILE, 'imdb_ids.json')   # {'movie/123': 'tt..', 'tv/456': ''}  ('' = TMDb has none)
SEED = '/storage/imdb/title.ratings.tsv.gz'    # one-off: file downloaded by hand on the master box
WEEK = 7 * 86400
NONE_RETRY = 14 * 86400                        # a title TMDb had no IMDb id for is asked again after this
_lock = threading.Lock()


def ensure_db(force=False):
    """Build / refresh imdb.db when it is missing or a week old. Blocking: run it in a background thread."""
    if not force and os.path.exists(DB) and time.time() - os.path.getmtime(DB) < WEEK:
        return False
    t0 = time.time()
    gz = DB + '.gz.tmp'
    src = SEED if os.path.exists(SEED) and not os.path.exists(DB) else gz
    if src == gz:
        req = urllib.request.Request(URL, headers={'User-Agent': 'Kodi'})
        with urllib.request.urlopen(req, timeout=60) as r, open(gz, 'wb') as f:
            while True:
                b = r.read(1 << 16)
                if not b:
                    break
                f.write(b)
    tmp = DB + '.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.execute('PRAGMA journal_mode=OFF')
    con.execute('PRAGMA synchronous=OFF')
    con.execute('CREATE TABLE r(tconst TEXT PRIMARY KEY, rating REAL, votes INTEGER) WITHOUT ROWID')
    with gzip.open(src, 'rt', encoding='utf-8') as f:
        next(f)  # header: tconst averageRating numVotes
        rows = (l.rstrip('\n').split('\t') for l in f)
        con.executemany('INSERT OR REPLACE INTO r VALUES (?,?,?)',
                        ((t, float(a), int(v)) for t, a, v in rows))
    con.commit()
    n = con.execute('SELECT COUNT(*) FROM r').fetchone()[0]
    con.close()
    if n < 100000:   # a broken download must not replace a good database
        os.remove(tmp)
        raise ValueError('only %d rows in %s' % (n, src))
    os.replace(tmp, DB)
    for p in (gz, SEED):
        if os.path.exists(p):
            os.remove(p)
    if src == SEED:
        try:
            os.rmdir(os.path.dirname(SEED))
        except OSError:
            pass
    log('imdb: %d ratings loaded in %.0f s' % (n, time.time() - t0))
    return True


def _key(it):
    return '%s/%s' % ('movie' if it['k'] == 'movie' else 'tv', it['id'])   # episodes: the show's id


def _ids(keys, net=True):
    """{key: tconst or ''} for these 'movie/123' / 'tv/456' keys; unknown ones are asked from TMDb (parallel)."""
    ids = load_json(IDS, {})
    now = time.time()
    need = [k for k in keys if k not in ids or (not ids[k] and now - ids.get('_none', {}).get(k, 0) > NONE_RETRY)]
    if need and net:
        t = TMDb(cache_path=os.devnull)   # nothing worth caching besides the id itself
        with ThreadPoolExecutor(max_workers=8) as ex:
            got = list(ex.map(lambda k: t.get(k + '/external_ids', 0), need))
        new = {}
        for k, d in zip(need, got):
            if d is not None:   # None = network error: ask again next time
                new[k] = d.get('imdb_id') or ''
        if new:
            with _lock:
                ids = load_json(IDS, {})   # other rows may have written meanwhile
                ids.update(new)
                none = ids.setdefault('_none', {})
                for k, v in new.items():
                    if v:
                        none.pop(k, None)
                    else:
                        none[k] = now
                tmp = '%s.%d.%d.tmp' % (IDS, os.getpid(), threading.get_ident())
                with open(tmp, 'w') as f:
                    json.dump(ids, f, separators=(',', ':'))
                os.replace(tmp, IDS)
    return ids


def attach(items, net=True):
    """Set it['imdb'] = (rating, votes) on each title that has an IMDb rating; pop it otherwise."""
    titles = [i for i in items if i.get('k') in ('movie', 'tv', 'episode') and i.get('id')]
    if not titles or not os.path.exists(DB):
        for i in titles:
            i.pop('imdb', None)
        return
    ids = _ids(sorted({_key(i) for i in titles}), net)
    tt = {k: ids.get(k) for k in {_key(i) for i in titles}}
    want = [v for v in set(tt.values()) if v]
    rat = {}
    if want:
        con = sqlite3.connect('file:%s?mode=ro' % urllib.parse.quote(DB), uri=True)
        try:
            for j in range(0, len(want), 500):
                part = want[j:j + 500]
                rat.update({r[0]: (r[1], r[2]) for r in con.execute(
                    'SELECT tconst, rating, votes FROM r WHERE tconst IN (%s)' % ','.join('?' * len(part)), part)})
        finally:
            con.close()
    for i in titles:
        r = rat.get(tt.get(_key(i)) or '')
        if r:
            i['imdb'] = r
        else:
            i.pop('imdb', None)


def warm():
    """Look up the IMDb ids of everything on the home rows now, so opening the home screen needs no network."""
    rows = (load_json(ROWS, {}).get('rows') or {}).values()
    items = [i for r in rows for i in r if isinstance(i, dict)]
    titles = [i for i in items if i.get('k') in ('movie', 'tv', 'episode') and i.get('id')]
    _ids(sorted({_key(i) for i in titles}))


def loop(mon, player):
    """service.py thread: refresh the ratings weekly (never while a video plays) and keep the id map warm."""
    if mon.waitForAbort(60):   # let Kodi and Elementum finish starting first
        return
    while not mon.abortRequested():
        try:
            if not player.isPlayingVideo():
                ensure_db()
        except Exception as ex:
            log('imdb: ratings update failed: %s' % ex, xbmc.LOGWARNING)
        try:
            warm()
        except Exception as ex:
            log('imdb: id warm-up failed: %s' % ex, xbmc.LOGWARNING)
        if mon.waitForAbort(3600):
            break
