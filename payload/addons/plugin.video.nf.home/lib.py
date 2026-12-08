# plugin.video.nf.home - shared code: history, TMDb, row building, state
# Rows are computed by the background service (service.py) and stored in rows.json,
# so the home-screen widgets only read a small JSON file and stay fast.
import glob, hashlib, json, os, random, re, sqlite3, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import xbmc, xbmcaddon, xbmcgui, xbmcvfs

ADDON_ID = 'plugin.video.nf.home'
PROFILE = xbmcvfs.translatePath('special://profile/addon_data/%s/' % ADDON_ID)
ROWS = os.path.join(PROFILE, 'rows.json')
GENRES = os.path.join(PROFILE, 'genres.json')   # the titles behind each category tile (kept out of rows.json)
STATE = os.path.join(PROFILE, 'state.json')
TCACHE = os.path.join(PROFILE, 'tmdb_cache.json')
IMG = 'https://image.tmdb.org/t/p/'
EL = 'plugin://plugin.video.elementum/'
LANG = 'en-US'
HOME = xbmcgui.Window(10000)
DAY = 86400
ROW_MAX = 25

RX_MOVIE = re.compile(r'(?:elementum/(?:library/play/)?movie/|nf\.home/\?play=movie&id=)(\d+)')  # claude 20261208: + nf.home fast Play
RX_EP = re.compile(r'(?:elementum/(?:library/play/)?show/|nf\.home/\?play=episode&id=)(\d+)(?:/season/|&s=)(\d+)(?:/episode/|&e=)(\d+)')
RX_SHOW = re.compile(r'/show/(\d+)')


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[NFHome] %s' % msg, level)


# ------------------------------------------------------------------ small file helpers

def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = '%s.%d.tmp' % (path, threading.get_ident())   # claude 20261130: rows load side by side, one tmp each
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def load_state():
    st = load_json(STATE, {})
    st.setdefault('mylist', [])      # [{k, id, title, year, plot, art, added}]
    st.setdefault('hidden', [])      # ['movie:123', 'tv:456']  (Not interested)
    st.setdefault('dismissed', {})   # {'movie:123' or 'tv:456': ts}  (removed from Continue Watching)
    return st


def bump_rev(wait=0):
    """Reload the home rows. wait > 0 keeps empty rows visible for that many seconds (the skin's
    NF.WidgetWait), so a row that was hidden because it was empty (My List) can load and appear."""
    if wait:
        HOME.setProperty('NF.WidgetWait', '1')
    HOME.setProperty('NF.Home.Rev', str(int(time.time() * 1000)))
    if wait:
        xbmc.Monitor().waitForAbort(wait)
        HOME.clearProperty('NF.WidgetWait')


# ------------------------------------------------------------------ box / labels

def box_owner():
    """Friend name for this box from the updater's manifest names (last 4 MAC digits), else ''."""
    names = load_json(xbmcvfs.translatePath('special://profile/addon_data/service.smoke.updater/state.json'), {}).get('names') or {}
    for nic in ('eth0', 'wlan0'):
        try:
            code = open('/sys/class/net/%s/address' % nic).read().strip()[-5:].replace(':', '')
        except (IOError, OSError):
            continue
        if code and code != '0000':
            return names.get(code, '')
    return ''


def publish_labels(labels):
    for k, v in labels.items():
        HOME.setProperty('NF.Home.%s' % k, v)


# ------------------------------------------------------------------ TMDb with a JSON cache

class TMDb:
    def __init__(self, cache_path=TCACHE):
        self.cache_path = cache_path
        self.cache = load_json(cache_path, {})
        self.lock = threading.Lock()
        self.key = None
        self.calls = 0
        try:
            th = xbmcaddon.Addon('plugin.video.themoviedb.helper').getAddonInfo('path')
            p = os.path.join(th, 'resources')
            if p not in sys.path:
                sys.path.insert(0, p)
            from tmdbhelper.lib.api.api_keys.tmdb import API_KEY
            self.key = API_KEY
        except Exception as ex:
            log('no tmdb key: %s' % ex, xbmc.LOGWARNING)

    def get(self, path, ttl, **params):
        ck = path + '?' + urllib.parse.urlencode(sorted(params.items()))
        with self.lock:
            hit = self.cache.get(ck)
        if hit and time.time() - hit['t'] < ttl:
            return hit['d']
        if not self.key:
            return hit['d'] if hit else None
        q = dict(params, api_key=self.key)
        url = 'https://api.themoviedb.org/3/%s?%s' % (path, urllib.parse.urlencode(q))
        try:
            d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Kodi'}), timeout=10).read().decode('utf-8'))
        except Exception as ex:
            log('tmdb %s failed: %s' % (path, ex), xbmc.LOGWARNING)
            return hit['d'] if hit else None
        with self.lock:
            self.cache[ck] = {'t': time.time(), 'd': d}
            self.calls += 1
        return d

    def save(self):
        cut = time.time() - 45 * DAY
        with self.lock:
            self.cache = {k: v for k, v in self.cache.items() if v['t'] > cut}
            save_json(self.cache_path, self.cache)

    def many(self, jobs, workers=6):
        """jobs: list of (path, ttl, params) -> list of results in order."""
        with ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(lambda j: self.get(j[0], j[1], **j[2]), jobs))


# ------------------------------------------------------------------ local watch history (Kodi's own database)

def _ts(s):
    try:
        return time.mktime(time.strptime(s, '%Y-%m-%d %H:%M:%S'))
    except Exception:
        return 0


def history():
    """One record per movie / episode played through Elementum on this box."""
    dbs = sorted(glob.glob(xbmcvfs.translatePath('special://database/MyVideos*.db')))
    if not dbs:
        return {}
    con = sqlite3.connect('file:%s?mode=ro' % dbs[-1], uri=True, timeout=5)
    rows = con.execute(
        "SELECT f.strFilename, f.playCount, f.lastPlayed, b.timeInSeconds, b.totalTimeInSeconds FROM files f "
        "LEFT JOIN bookmark b ON b.idFile=f.idFile AND b.type=1 "
        "WHERE (f.strFilename LIKE 'plugin://plugin.video.elementum/%' OR f.strFilename LIKE 'plugin://plugin.video.nf.home/?play=%') AND f.lastPlayed IS NOT NULL").fetchall()
    con.close()
    recs = {}
    for path, pc, last, pos, total in rows:
        m = RX_MOVIE.search(path)
        if m:
            key = ('movie', int(m.group(1)), 0, 0)
        else:
            m = RX_EP.search(path)
            if not m:
                continue
            key = ('tv', int(m.group(1)), int(m.group(2)), int(m.group(3)))
        ts = _ts(last)
        r = recs.setdefault(key, {'k': key[0], 'id': key[1], 's': key[2], 'e': key[3], 'ts': 0, 'played_ts': 0, 'bm': None})
        r['ts'] = max(r['ts'], ts)
        if pc:
            r['played_ts'] = max(r['played_ts'], ts)
        if total and pos and (not r['bm'] or ts >= r['bm']['ts']):
            r['bm'] = {'pos': float(pos), 'total': float(total), 'ts': ts, 'path': path}
    for r in recs.values():
        bm = r['bm']
        frac = bm['pos'] / bm['total'] if bm else 0
        r['frac'] = frac
        # Kodi keeps playCount from an earlier viewing, so a bookmark decides: 2-90% = still watching
        r['inprogress'] = bool(bm) and 0.02 <= frac <= 0.90
        r['finished'] = (r['played_ts'] > 0 and not r['inprogress']) or frac > 0.90
        r['engaged'] = r['finished'] or frac >= 0.25
    return recs


# ------------------------------------------------------------------ item helpers

def _year(d):
    return (d or '')[:4]


def item_from_tmdb(k, r, genres):
    """k = 'movie' or 'tv'; r = a TMDb list result."""
    return {
        'k': k, 'id': r['id'],
        'title': r.get('title') or r.get('name') or '',
        'year': _year(r.get('release_date') or r.get('first_air_date')),
        'date': r.get('release_date') or r.get('first_air_date') or '',
        'plot': r.get('overview') or '',
        'poster': r.get('poster_path'), 'fanart': r.get('backdrop_path'),
        'rating': r.get('vote_average') or 0, 'votes': r.get('vote_count') or 0,
        'genres': [genres.get(g) for g in r.get('genre_ids', []) if genres.get(g)],
    }


def usable(r, today):
    if r.get('adult') or not r.get('poster_path') or (r.get('vote_count') or 0) < 30:
        return False
    d = r.get('release_date') or r.get('first_air_date') or ''
    return bool(d) and d <= today


def daily_jitter(key):
    return random.Random('%s:%s' % (time.strftime('%Y%m%d'), key)).uniform(0.9, 1.1)


# ------------------------------------------------------------------ Elementum Trakt recommendations (only where Elementum has a Trakt login)

def elementum_trakt_recs(kind):
    try:
        s = open(xbmcvfs.translatePath('special://profile/addon_data/plugin.video.elementum/settings.xml'), encoding='utf-8').read()
        if not re.search(r'<setting id="trakt_token"[^>]*>[^<]+</setting>', s):
            return []
        url = 'http://127.0.0.1:65220/%s/trakt/recommendations' % ('movies' if kind == 'movie' else 'shows')
        d = json.loads(urllib.request.urlopen(url, timeout=25).read().decode('utf-8'))
    except Exception as ex:
        log('trakt recs (%s) unavailable: %s' % (kind, ex))
        return []
    out = []
    for it in d.get('items', []):
        m = (RX_MOVIE if kind == 'movie' else RX_SHOW).search(it.get('path', ''))
        if m:
            out.append(int(m.group(1)))
    return out


# ------------------------------------------------------------------ the row builder

class Builder:
    def __init__(self):
        self.t = TMDb()
        self.today = time.strftime('%Y-%m-%d')
        self.state = load_state()
        self.hidden = set(self.state['hidden'])
        self.mylist = set('%s:%s' % (m['k'], m['id']) for m in self.state['mylist'])
        self.genres = {}
        self.pool = {'movie': [], 'tv': []}
        self.because_sid = {}   # seed of the "Because you watched" row, for its See all page
        for k in ('movie', 'tv'):
            g = self.t.get('genre/%s/list' % k, 30 * DAY, language=LANG) or {}
            self.genres.update({x['id']: x['name'] for x in g.get('genres', [])})

    # --- continue watching + next episode
    def continue_rows(self, hist):
        now = time.time()
        dismissed = self.state['dismissed']
        items = []
        by_show = {}
        for r in hist.values():
            if r['k'] == 'tv':
                by_show.setdefault(r['id'], []).append(r)
        # in-progress movies
        for r in hist.values():
            if r['k'] == 'movie' and r['inprogress'] and now - r['ts'] < 90 * DAY:
                if dismissed.get('movie:%d' % r['id'], 0) < r['ts'] and 'movie:%d' % r['id'] not in self.hidden:
                    items.append(('movie', r, None))
        # shows: newest episode in progress, else the next episode after the newest finished one
        nexts = []
        for sid, eps in by_show.items():
            eps.sort(key=lambda x: x['ts'], reverse=True)
            top = eps[0]
            if now - top['ts'] > 120 * DAY or dismissed.get('tv:%d' % sid, 0) >= top['ts'] or 'tv:%d' % sid in self.hidden:
                continue
            if top['inprogress']:
                items.append(('ep', top, None))
            elif top['finished']:
                nexts.append((sid, top, set((e['s'], e['e']) for e in eps if e['finished'])))
        shows = dict(zip([n[0] for n in nexts], self.t.many([('tv/%d' % n[0], DAY, {'language': LANG}) for n in nexts])))
        for sid, top, done in nexts:
            show = shows.get(sid)
            if not show:
                continue
            counts = {s['season_number']: s.get('episode_count') or 0 for s in show.get('seasons', [])}
            la = show.get('last_episode_to_air') or {}
            last_aired = (la.get('season_number') or 0, la.get('episode_number') or 0)
            s, e = top['s'], top['e']
            for _ in range(4):
                if e < counts.get(s, 0):
                    e += 1
                elif counts.get(s + 1, 0) > 0:
                    s, e = s + 1, 1
                else:
                    s = None
                    break
                if (s, e) not in done:
                    break
            if s is None or (s, e) > last_aired or (s, e) in done:
                continue
            items.append(('next', top, {'show': show, 's': s, 'e': e}))
        items.sort(key=lambda x: x[1]['ts'], reverse=True)
        items = items[:20]
        # details: movies and shows (cached), episode titles / stills
        jobs = []
        for kind, r, nx in items:
            if kind == 'movie':
                jobs.append(('movie/%d' % r['id'], 7 * DAY, {'language': LANG}))
            elif kind == 'ep':
                jobs.append(('tv/%d' % r['id'], DAY, {'language': LANG}))
            else:
                jobs.append(None)
        det = self.t.many([j for j in jobs if j])
        det_it = iter(det)
        ep_jobs = []
        out = []
        for (kind, r, nx), j in zip(items, jobs):
            d = next(det_it) if j else nx['show']
            if not d:
                continue
            if kind == 'movie':
                out.append({'k': 'movie', 'id': r['id'], 'title': d.get('title', ''), 'year': _year(d.get('release_date')),
                            'plot': d.get('overview', ''), 'poster': d.get('poster_path'), 'fanart': d.get('backdrop_path'),
                            'genres': [g['name'] for g in d.get('genres', [])], 'rating': d.get('vote_average') or 0,
                            'pos': r['bm']['pos'], 'total': r['bm']['total'], 'path': r['bm']['path'], 'ts': r['ts']})
            else:
                s, e = (r['s'], r['e']) if kind == 'ep' else (nx['s'], nx['e'])
                it = {'k': 'episode', 'id': r['id'], 's': s, 'e': e, 'show': d.get('name', ''), 'year': _year(d.get('first_air_date')),
                      'plot': d.get('overview', ''), 'poster': d.get('poster_path'), 'fanart': d.get('backdrop_path'),
                      'genres': [g['name'] for g in d.get('genres', [])], 'rating': d.get('vote_average') or 0, 'ts': r['ts'],
                      'next': kind == 'next'}
                if kind == 'ep':
                    it.update(pos=r['bm']['pos'], total=r['bm']['total'], path=r['bm']['path'])
                out.append(it)
                ep_jobs.append((it, ('tv/%d/season/%d/episode/%d' % (r['id'], s, e), 30 * DAY, {'language': LANG})))
        for it, ed in zip([x[0] for x in ep_jobs], self.t.many([x[1] for x in ep_jobs])):
            ed = ed or {}
            it['title'] = ed.get('name') or 'Episode %d' % it['e']
            it['still'] = ed.get('still_path')
            if ed.get('overview'):
                it['plot'] = ed['overview']
            if ed.get('runtime') and 'total' not in it:
                it['runtime'] = ed['runtime'] * 60
        return out

    # --- recommendation rows
    def recs_for(self, k, ids):
        return dict(zip(ids, self.t.many([('%s/%d/recommendations' % (k, i), 3 * DAY, {'language': LANG, 'page': 1}) for i in ids])))

    def picks_and_because(self, k, hist, fallback):
        seen = set(r['id'] for r in hist.values() if r['k'] == k)
        latest = {}
        for r in hist.values():
            if r['k'] == k and r['engaged'] and '%s:%d' % (k, r['id']) not in self.hidden:
                latest[r['id']] = max(latest.get(r['id'], 0), r['ts'])
        seeds = [i for i, _ in sorted(latest.items(), key=lambda x: x[1], reverse=True)][:12]
        recs = self.recs_for(k, seeds)
        bad = lambda r: r['id'] in seen or '%s:%d' % (k, r['id']) in self.hidden or not usable(r, self.today)
        score, meta = {}, {}
        for i, sid in enumerate(seeds):
            w = 0.88 ** i
            for rank, r in enumerate((recs.get(sid) or {}).get('results', [])[:20]):
                if bad(r):
                    continue
                score[r['id']] = score.get(r['id'], 0) + w * (1.0 - rank / 30.0)
                meta[r['id']] = r
        trakt = elementum_trakt_recs(k)
        if trakt:
            missing = [i for i in trakt[:40] if i not in meta and i not in seen]
            for i, d in zip(missing, self.t.many([('%s/%d' % (k, i), 7 * DAY, {'language': LANG}) for i in missing])):
                if d:
                    d = dict(d, genre_ids=[g['id'] for g in d.get('genres', [])])
                    if not bad(d):
                        meta[i] = d
            for rank, i in enumerate(trakt[:40]):
                if i in meta:
                    score[i] = score.get(i, 0) + 0.7 * (1.0 - rank / 60.0)
        for i in score:
            r = meta[i]
            score[i] *= (0.6 + 0.04 * min(r.get('vote_average') or 0, 10)) * daily_jitter(i)
        ranked = sorted(score, key=score.get, reverse=True)
        picks = [item_from_tmdb(k, meta[i], self.genres) for i in ranked[:ROW_MAX]]
        self.pool[k] = [item_from_tmdb(k, meta[i], self.genres) for i in ranked[:250]]   # "For you" inside a category
        if len(picks) < 8:  # new box without history: start from what is popular
            have = set(p['id'] for p in picks)
            picks += [x for x in fallback if x['id'] not in seen and x['id'] not in have][:ROW_MAX - len(picks)]
        # because you watched: rotate daily among the 5 most recent seeds with enough fresh titles
        because, label = [], ''
        cands = [s for s in seeds[:5] if len([r for r in (recs.get(s) or {}).get('results', []) if not bad(r)]) >= 8]
        if cands:
            sid = cands[int(time.strftime('%j')) % len(cands)]
            self.because_sid[k] = sid
            because = [item_from_tmdb(k, r, self.genres) for r in recs[sid]['results'] if not bad(r)][:ROW_MAX]
            d = self.t.get('%s/%d' % (k, sid), 7 * DAY, language=LANG) or {}
            label = 'Because you watched %s' % (d.get('title') or d.get('name') or '')
        return picks, because, label

    def tmdb_list(self, k, path, ttl, pages=2, **params):
        res = []
        for d in self.t.many([(path, ttl, dict(params, language=LANG, page=p)) for p in range(1, pages + 1)]):
            res += (d or {}).get('results', [])
        out, have = [], set()
        for r in res:
            if r['id'] in have or '%s:%d' % (k, r['id']) in self.hidden or not usable(r, self.today):
                continue
            have.add(r['id'])
            out.append(item_from_tmdb(k, r, self.genres))
        return out[:ROW_MAX]

    def genre_rows(self, k, picks):
        """Category tiles (Horror, Comedy...) ordered by this box's taste, plus the titles behind each tile."""
        skip = {10770} if k == 'movie' else {10763, 10764, 10766, 10767}   # TV movie / news, reality, soap, talk
        gl = [g for g in ((self.t.get('genre/%s/list' % k, 30 * DAY, language=LANG) or {}).get('genres') or []) if g['id'] not in skip]
        taste = {}
        for rank, it in enumerate(picks):
            for name in it.get('genres', []):
                taste[name] = taste.get(name, 0) + max(0.1, 1 - rank / 40.0)
        gl.sort(key=lambda g: -taste.get(g['name'], 0))
        jobs = [('discover/%s' % k, DAY, {'language': LANG, 'sort_by': 'popularity.desc', 'with_genres': g['id'], 'page': p,
                                          'vote_count.gte': 150 if k == 'movie' else 60}) for g in gl for p in (1, 2)]
        res = self.t.many(jobs)
        tiles, lists = [], {}
        for i, g in enumerate(gl):
            items, have = [], set()
            for d in res[2 * i:2 * i + 2]:
                for r in (d or {}).get('results', []):
                    if r['id'] in have or '%s:%d' % (k, r['id']) in self.hidden or not usable(r, self.today):
                        continue
                    have.add(r['id'])
                    items.append(item_from_tmdb(k, r, self.genres))
            if len(items) < 8:
                continue
            lists[str(g['id'])] = items
            # tile picture: the most popular title with a backdrop, changing daily among the top 5
            top = [x for x in items[:5] if x.get('fanart')] or items[:1]
            pick = top[int(time.strftime('%j')) % len(top)]
            tiles.append({'k': 'genre', 'gk': k, 'id': g['id'], 'title': g['name'], 'fanart': pick.get('fanart'),
                          'poster': pick.get('poster'), 'plot': ', '.join(x['title'] for x in items[:6]) + '…'})
        return tiles, lists

    def logos(self, rows):
        """Clear logos for the first items of each row (hero banner on the home screen), cached for a month."""
        want = []
        for items in rows.values():
            for it in items[:25]:   # claude 20261130: every title a row shows (was 10; later ones waited for TMDbHelper)
                if it['k'] == 'genre':
                    continue
                k = 'tv' if it['k'] in ('tv', 'episode') else 'movie'
                want.append((k, it['id']))
        want = list(dict.fromkeys(want))
        res = self.t.many([('%s/%d/images' % (k, i), 30 * DAY, {'include_image_language': 'en,null'}) for k, i in want])
        logo = {}
        for (k, i), d in zip(want, res):
            ls = (d or {}).get('logos') or []
            if ls:
                logo[(k, i)] = ls[0]['file_path']
        for items in rows.values():
            for it in items:
                if it['k'] == 'genre':
                    continue
                k = 'tv' if it['k'] in ('tv', 'episode') else 'movie'
                if (k, it['id']) in logo:
                    it['logo'] = logo[(k, it['id'])]

    def runtimes(self, rows):
        """Movie runtimes (TMDb details, cached a week) so the info line can show the end time."""
        want = list(dict.fromkeys(it['id'] for items in rows.values() for it in items[:20]
                                  if it['k'] == 'movie' and not it.get('total') and not it.get('runtime')))
        res = self.t.many([('movie/%d' % i, 7 * DAY, {'language': LANG}) for i in want])
        rt = {i: (d or {}).get('runtime') for i, d in zip(want, res)}
        for items in rows.values():
            for it in items:
                if it['k'] == 'movie' and not it.get('total') and rt.get(it['id']):
                    it['runtime'] = rt[it['id']] * 60

    def build(self):
        t0 = time.time()
        hist = history()
        rows = {}
        rows['continue'] = self.continue_rows(hist)
        d75 = time.strftime('%Y-%m-%d', time.localtime(time.time() - 75 * DAY))
        rows['trending_movie'] = self.tmdb_list('movie', 'trending/movie/week', 6 * 3600)
        rows['trending_tv'] = self.tmdb_list('tv', 'trending/tv/week', 6 * 3600)
        rows['new_movie'] = self.tmdb_list('movie', 'discover/movie', 12 * 3600, sort_by='popularity.desc', with_release_type='4|5',
                                           **{'release_date.gte': d75, 'release_date.lte': self.today, 'vote_count.gte': 40})
        rows['new_tv'] = self.tmdb_list('tv', 'discover/tv', 12 * 3600, sort_by='popularity.desc',
                                        without_genres='10762|10763|10764|10766|10767',
                                        **{'first_air_date.gte': d75, 'first_air_date.lte': self.today, 'vote_count.gte': 15})
        labels = {}
        for k in ('movie', 'tv'):
            picks, because, label = self.picks_and_because(k, hist, rows['trending_%s' % k])
            rows['picks_%s' % k] = picks
            rows['because_%s' % k] = because
            labels['Because.%s' % ('Movie' if k == 'movie' else 'TV')] = label
        genre_lists = {}
        for k in ('movie', 'tv'):
            rows['genres_%s' % k], genre_lists[k] = self.genre_rows(k, rows['picks_%s' % k])
        owner = box_owner()
        labels['Picks'] = 'Top Picks for %s' % (owner or 'You')
        self.logos(rows)
        self.runtimes(rows)
        self.t.save()
        genre_lists['pool'] = self.pool
        save_json(GENRES, genre_lists)
        data = {'built': time.time(), 'labels': labels, 'rows': rows, 'src': self.because_sid}
        log('built rows in %.1fs (%d TMDb calls): %s' % (time.time() - t0, self.t.calls,
                                                         ', '.join('%s=%d' % (k, len(v)) for k, v in rows.items())))
        return data


CATEGORY_LISTS = ('foryou', 'new', 'popular', 'best', 'all')


def category_list(kind, gid, which):
    """Rows of a category page (window 1106): fetched when the page opens, cached for 12 hours,
    one cache file per row so the rows can load side by side."""
    today = time.strftime('%Y-%m-%d')
    hidden = set(load_state()['hidden'])
    gid = int(gid)
    out = []
    if which == 'foryou':
        t = TMDb(os.path.join(PROFILE, 'cat_names.json'))
        names = {g['id']: g['name'] for g in ((t.get('genre/%s/list' % kind, 30 * DAY, language=LANG) or {}).get('genres') or [])}
        t.save()
        name = names.get(gid, '')
        out = [i for i in load_json(GENRES, {}).get('pool', {}).get(kind, []) if name and name in i.get('genres', [])]
    else:
        t = TMDb(os.path.join(PROFILE, 'cat_%s.json' % which))
        genres = {g['id']: g['name'] for g in ((t.get('genre/%s/list' % kind, 30 * DAY, language=LANG) or {}).get('genres') or [])}
        date = 'primary_release_date' if kind == 'movie' else 'first_air_date'
        p = {'language': LANG, 'with_genres': gid}
        pages = 2
        if which == 'popular':
            p.update({'sort_by': 'popularity.desc', 'vote_count.gte': 50})
        elif which == 'new':
            year_ago = time.strftime('%Y-%m-%d', time.localtime(time.time() - 365 * DAY))
            p.update({'sort_by': date + '.desc', 'vote_count.gte': 30, date + '.gte': year_ago, date + '.lte': today})
        elif which == 'best':
            p.update({'sort_by': 'vote_average.desc', 'vote_count.gte': 1500 if kind == 'movie' else 400})
        else:  # all: a long row, most popular first
            p.update({'sort_by': 'popularity.desc', 'vote_count.gte': 30})
            pages = 10
        res = t.many([('discover/%s' % kind, 12 * 3600, dict(p, page=n)) for n in range(1, pages + 1)])
        t.save()
        have = set()
        for d in res:
            for r in (d or {}).get('results', []):
                if r['id'] not in have and usable(r, today):
                    have.add(r['id'])
                    out.append(item_from_tmdb(kind, r, genres))
    if which in ('foryou', 'new'):
        seen = set(r['id'] for r in history().values() if r['k'] == kind)
        out = [i for i in out if i['id'] not in seen]
    out = [i for i in out if '%s:%d' % (kind, i['id']) not in hidden]
    try:
        add_logos(out[:20], kind, os.path.join(PROFILE, 'logos_%s.json' % which))   # claude 20261130: hero logo at once
    except Exception as ex:
        log('logos for %s failed: %s' % (which, ex), xbmc.LOGWARNING)
    return out


def add_logos(items, kind, cache):
    t = TMDb(cache)
    res = t.many([('%s/%d/images' % (kind, i['id']), 30 * DAY, {'include_image_language': 'en,null'}) for i in items])
    t.save()
    for it, d in zip(items, res):
        ls = (d or {}).get('logos') or []
        if ls:
            it['logo'] = ls[0]['file_path']


# ------------------------------------------------------------------ "See all" grid pages (claude 20261129)
# A row shows 20 titles and ends with a "See all" tile; it opens a poster grid in the Videos window,
# 2 TMDb pages (~40 titles) per grid page and a "Next page" tile at the end.

def _src(src, kind, sid, today):
    """-> (TMDb path, params, cache seconds) for a grid source, or None."""
    if src == 'trending':
        return 'trending/%s/week' % kind, {}, 6 * 3600
    if src == 'new':
        d75 = time.strftime('%Y-%m-%d', time.localtime(time.time() - 75 * DAY))
        if kind == 'movie':
            return 'discover/movie', {'sort_by': 'popularity.desc', 'with_release_type': '4|5', 'release_date.gte': d75,
                                      'release_date.lte': today, 'vote_count.gte': 40}, 12 * 3600
        return 'discover/tv', {'sort_by': 'popularity.desc', 'without_genres': '10762|10763|10764|10766|10767',
                               'first_air_date.gte': d75, 'first_air_date.lte': today, 'vote_count.gte': 15}, 12 * 3600
    if src == 'because' and str(sid).isdigit():
        return '%s/%d/recommendations' % (kind, int(sid)), {}, 3 * DAY
    if src.startswith('cat_') and str(sid).isdigit():
        which = src[4:]
        date = 'primary_release_date' if kind == 'movie' else 'first_air_date'
        p = {'with_genres': int(sid)}
        if which == 'popular':
            p.update({'sort_by': 'popularity.desc', 'vote_count.gte': 50})
        elif which == 'new':
            year_ago = time.strftime('%Y-%m-%d', time.localtime(time.time() - 365 * DAY))
            p.update({'sort_by': date + '.desc', 'vote_count.gte': 30, date + '.gte': year_ago, date + '.lte': today})
        elif which == 'best':
            p.update({'sort_by': 'vote_average.desc', 'vote_count.gte': 1500 if kind == 'movie' else 400})
        else:
            return None
        return 'discover/%s' % kind, p, 12 * 3600
    return None


def grid_page(src, kind, sid, page, per=2):
    """-> (items, has_more) for one grid page."""
    today = time.strftime('%Y-%m-%d')
    s = _src(src, kind, sid, today)
    if not s:
        return [], False
    path, params, ttl = s
    t = TMDb(os.path.join(PROFILE, 'grid_cache.json'))
    genres = {g['id']: g['name'] for g in ((t.get('genre/%s/list' % kind, 30 * DAY, language=LANG) or {}).get('genres') or [])}
    res = t.many([(path, ttl, dict(params, language=LANG, page=p)) for p in range((page - 1) * per + 1, page * per + 1)])
    t.save()
    total = max([(d or {}).get('total_pages') or 0 for d in res] or [0])
    hidden = set(load_state()['hidden'])
    seen = set(r['id'] for r in history().values() if r['k'] == kind) if src in ('cat_new', 'because') else set()
    out, have = [], set()
    for d in res:
        for r in (d or {}).get('results', []):
            if r['id'] in have or r['id'] in seen or '%s:%d' % (kind, r['id']) in hidden or not usable(r, today):
                continue
            have.add(r['id'])
            out.append(item_from_tmdb(kind, r, genres))
    if out:   # one details call per title: runtime + US rating + clear logo, so nothing loads later on focus
        meta_p = os.path.join(PROFILE, 'grid_meta.json')
        meta, now = load_json(meta_p, {}), time.time()
        key = lambda i: '%s:%d' % (kind, i['id'])
        need = [i for i in out if now - meta.get(key(i), {}).get('t', 0) > 7 * DAY]
        if need:
            # raw answers are large (every image of the title), so keep only the three fields, not the response
            td = TMDb(os.path.join(PROFILE, 'grid_nocache.json'))
            extra = 'release_dates,images' if kind == 'movie' else 'images'
            det = td.many([('%s/%d' % (kind, i['id']), 7 * DAY, {'language': LANG, 'append_to_response': extra,
                                                                'include_image_language': 'en,null'}) for i in need], workers=12)
            for i, d in zip(need, det):
                d, m = d or {}, {'t': now}
                logos = (d.get('images') or {}).get('logos') or []
                if logos:
                    m['logo'] = logos[0]['file_path']
                if d.get('runtime'):
                    m['runtime'] = d['runtime'] * 60
                for rel in (d.get('release_dates') or {}).get('results', []):
                    if rel.get('iso_3166_1') == 'US':
                        certs = [x.get('certification') for x in rel.get('release_dates', []) if x.get('certification')]
                        if certs:
                            m['mpaa'] = certs[0]
                meta[key(i)] = m
            save_json(meta_p, {k: v for k, v in meta.items() if now - v.get('t', 0) < 30 * DAY})
        for it in out:
            for f in ('logo', 'runtime', 'mpaa'):
                if f in meta.get(key(it), {}):
                    it[f] = meta[key(it)][f]
    return out, page * per < min(total, 500)


def rows_hash(data):
    return hashlib.md5(json.dumps([data['labels'], data['rows']], sort_keys=True).encode()).hexdigest()


def rebuild(wait=0):
    old = load_json(ROWS, {})
    data = Builder().build()
    publish_labels(data['labels'])
    changed = not old or rows_hash(old) != rows_hash(data)
    save_json(ROWS, data)
    if changed or wait:
        bump_rev(wait)
    return changed
