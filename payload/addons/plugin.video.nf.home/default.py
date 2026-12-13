# plugin.video.nf.home - home-screen rows (reads rows.json written by the service; no network here)
import json, os, re, sys, time, urllib.parse
import xbmc, xbmcgui, xbmcplugin
from lib import EL, IMG, ROWS, GENRES, HOME, PROFILE,category_list, load_json, load_state, save_json, STATE, bump_rev, publish_labels, log

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip('-').isdigit() else -1
ARGS = dict(urllib.parse.parse_qsl(sys.argv[2][1:])) if len(sys.argv) > 2 else {}
BASE = 'plugin://plugin.video.nf.home/'

ROW_NAMES = [
    ('continue', 'Continue Watching'), ('picks_movie', 'Top Picks: Movies'), ('picks_tv', 'Top Picks: TV Shows'),
    ('because_movie', 'Because you watched (movie)'), ('because_tv', 'Because you watched (show)'),
    ('mylist', 'My List'), ('trending_movie', 'Trending Movies'), ('trending_tv', 'Trending TV Shows'),
    ('new_movie', 'New Releases'), ('new_tv', 'New Shows'),
    ('genres_movie', 'Movie Categories'), ('genres_tv', 'TV Categories'),
]


def imdb_attach(items):
    """claude 20261209: IMDb rating onto each title (it['imdb']); a failure just leaves titles without a rating."""
    try:
        import imdb
        imdb.attach(items)
    except Exception as ex:
        log('imdb ratings failed: %s' % ex, xbmc.LOGWARNING)


def img(p, size):
    return IMG + size + p if p else ''


def q(s):
    return urllib.parse.quote(s, safe='')


def genre_tile(it):
    li = xbmcgui.ListItem(label=it['title'], offscreen=True)
    li.setProperty('nf.shortplot', ' ')   # claude 20261129: no plot on a category chip (the title list looked like a movie plot)
    li.getVideoInfoTag().setTitle(it['title'])
    li.getVideoInfoTag().setGenres(['Most popular now'])   # subtitle under the tile (the skin shows "Folder" otherwise)
    # slim designed chip (resources/genres/<id>.png) shown in the "Genre" row style; no movie picture
    chip = 'special://home/addons/plugin.video.nf.home/resources/genres/%d.png' % it['id']
    li.setArt({'poster': chip, 'thumb': chip, 'icon': chip})
    name = '%s %s' % (it['title'], 'Movies' if it['gk'] == 'movie' else 'TV Shows')
    url = BASE + '?action=open_genre&type=%s&id=%d&name=%s' % (it['gk'], it['id'], q(name))
    li.setProperty('nf.onclick', url)   # the skin runs this with RunPlugin, so no Videos window opens underneath
    li.setProperty('nf.chip', '1')      # the skin hides the row title on the chips row
    return url, li, True


def open_genre(kind, gid, name):
    """Category page = skin window 1106 with five rows that read these properties."""
    HOME.setProperty('NF.Genre.Type', kind)
    HOME.setProperty('NF.Genre.Id', str(gid))
    HOME.setProperty('NF.Genre.Name', name)
    xbmc.executebuiltin('ActivateWindow(1106)')


_END = re.compile(r'[.!?\u2026]["\u201d\u2019)]?(?=\s)')
_ABBR = re.compile(r'(?:\b(?:Dr|Mr|Mrs|Ms|St|Jr|Sr|vs|Lt|Col|Gen|Prof|Mt|No)|\b[A-Z]|\.[A-Z])\.$')


def short_plot(p, lim=230, minlen=80):
    """Whole sentences up to ~lim chars; a too long or too short result is cut at a word end with an ellipsis."""
    p = ' '.join((p or '').split())
    if len(p) <= lim:
        return p
    out = ''
    for m in _END.finditer(p):
        if m.end() > lim:
            break
        if not _ABBR.search(p[:m.start() + 1]):
            out = p[:m.end()]
    if len(out) >= minlen:
        return out
    cut = p[:lim].rsplit(' ', 1)[0].rstrip(' ,;:-\u2013\u2014')
    return cut + '\u2026'


WATCHED = load_json(os.path.join(PROFILE, 'watched.json'), {})  # claude 20261208: local watched list, never cleared


def make_item(it, dismiss_key=None):
    k = it['k']
    if k == 'genre':
        return genre_tile(it)
    if k == 'movie':
        label = it['title']
        path = it.get('path') or BASE + '?play=movie&id=%d' % it['id']  # claude 20261208: fast Play (sources.py)
        folder = False
    elif k == 'tv':
        label = it['title']
        path = EL + 'show/%d/seasons' % it['id']
        folder = True
    else:
        label = '%s  ·  S%dE%d' % (it['show'], it['s'], it['e'])
        path = it.get('path') or BASE + '?play=episode&id=%d&s=%d&e=%d' % (it['id'], it['s'], it['e'])
        folder = False
    li = xbmcgui.ListItem(label=label, offscreen=True)
    tag = li.getVideoInfoTag()
    tag.setMediaType({'movie': 'movie', 'tv': 'tvshow'}.get(k, 'episode'))
    tag.setTitle(it.get('title') or label)
    tag.setPlot(it.get('plot') or '')
    li.setProperty('nf.shortplot', short_plot(it.get('plot')))
    if it.get('year', '').isdigit():
        tag.setYear(int(it['year']))
    if it.get('date'):
        tag.setPremiered(it['date'])
    if it.get('genres'):
        tag.setGenres(it['genres'])
    if it.get('imdb'):   # claude 20261209: IMDb rating (imdb.py), no TMDb fallback
        tag.setRating(float(it['imdb'][0]), int(it['imdb'][1]), 'imdb', True)
    wkey = 'movie:%d' % it['id'] if k == 'movie' else ('episode:%d:%d:%d' % (it['id'], it['s'], it['e']) if k == 'episode' else '')
    if wkey and wkey in WATCHED:  # claude 20261208: seen on this box (service.py), shown before Trakt catches up
        tag.setPlaycount(1)
    if k == 'episode':
        tag.setTvShowTitle(it['show'])
        tag.setSeason(it['s'])
        tag.setEpisode(it['e'])
        tag.setUniqueIDs({'tmdb': str(it['id'])}, 'tmdb')
    elif k == 'tv':
        tag.setTvShowTitle(it['title'])
        tag.setUniqueIDs({'tmdb': str(it['id'])}, 'tmdb')
    else:
        tag.setUniqueIDs({'tmdb': str(it['id'])}, 'tmdb')
    if it.get('total'):
        tag.setResumePoint(float(it['pos']), float(it['total']))
        tag.setDuration(int(it['total']))
        li.setProperty('nf.remaining', '%d min left' % max(1, int((it['total'] - it['pos']) / 60)))
    elif it.get('runtime'):
        tag.setDuration(int(it['runtime']))
    if it.get('mpaa'):
        tag.setMpaa('Rated ' + it['mpaa'])
    art = {}
    if it.get('poster'):
        art['poster'] = img(it['poster'], 'w500')
    if it.get('fanart'):
        art['fanart'] = img(it['fanart'], 'w1280')
        art['landscape'] = art['fanart']
    if it.get('still'):
        art['thumb'] = img(it['still'], 'w780')
        art['landscape'] = art['thumb']
    elif art.get('landscape'):
        art['thumb'] = art['landscape']
    if it.get('logo'):
        art['clearlogo'] = img(it['logo'], 'w500')
    for a, v in (it.get('art') or {}).items():  # My List items keep the artwork they were saved with
        art.setdefault(a, v)
    if k == 'episode':
        for a in ('poster', 'fanart', 'clearlogo'):
            if a in art:
                art['tvshow.' + a] = art[a]
    li.setArt(art)
    if it.get('next'):
        li.setProperty('nf.next', 'true')
    cm = []
    if k == 'movie':
        cm.append(('Choose stream…', 'PlayMedia(%smovie/%d/links/%s)' % (EL, it['id'], q('%s (%s)' % (it['title'], it.get('year', ''))))))
    elif k == 'episode':
        cm.append(('Choose stream…', 'PlayMedia(%sshow/%d/season/%d/episode/%d/links/%s)' % (
            EL, it['id'], it['s'], it['e'], q('%s S%02dE%02d' % (it['show'], it['s'], it['e'])))))
        cm.append(('Go to show', 'ActivateWindow(Videos,%sshow/%d/seasons,return)' % (EL, it['id'])))
    if dismiss_key:
        cm.append(('Remove from Continue Watching', 'RunPlugin(%s?action=dismiss&key=%s)' % (BASE, dismiss_key)))
    li.addContextMenuItems(cm)
    if not folder:
        li.setProperty('IsPlayable', 'true')
    return path, li, folder


def list_row(row, kind):
    data = load_json(ROWS, {})
    publish_labels(data.get('labels', {}))
    st = load_state()
    hidden = set(st['hidden'])
    if row == 'mylist':
        items = sorted(st['mylist'], key=lambda m: m.get('added', 0), reverse=True)
    elif row == 'cat':
        try:
            items = category_list(kind, ARGS.get('id', '0'), ARGS.get('list', 'popular'))
        except Exception as ex:
            log('category %s failed: %s' % (ARGS, ex), xbmc.LOGWARNING)
            items = []
    elif row == 'genre':
        items = load_json(GENRES, {}).get(kind, {}).get(ARGS.get('id', ''), [])
        name = next((t['title'] for t in (data.get('rows') or {}).get('genres_%s' % kind, []) if str(t['id']) == ARGS.get('id')), '')
        xbmcplugin.setPluginCategory(HANDLE, '%s %s' % (name, 'Movies' if kind == 'movie' else 'TV Shows'))
    else:
        items = (data.get('rows') or {}).get(row, [])
    if kind in ('movie', 'tv') and row not in ('genre', 'cat'):
        items = [i for i in items if i['k'] == 'genre' or (i['k'] == 'movie') == (kind == 'movie')]
    imdb_attach(items)
    out = []
    for it in items:
        key = '%s:%d' % ('movie' if it['k'] == 'movie' else 'tv', it['id'])
        if it['k'] == 'genre':
            key = None
        if (key and key in hidden) or (row == 'continue' and st['dismissed'].get(key, 0) >= it.get('ts', 0)):
            continue
        try:
            out.append(make_item(it, key if row == 'continue' else None))
        except Exception as ex:
            log('item failed %s: %s' % (it.get('id'), ex), xbmc.LOGWARNING)
    if ARGS.get('all') == '1':
        xbmcplugin.setPluginCategory(HANDLE, ARGS.get('name', ''))
    elif not row.startswith('genres_') and row != 'genre':
        more = see_all_url(row, kind or PAGED.get(row, ('', ''))[1], len(out), data)
        if more:
            out = out[:ROW_LIMIT] + [tile('See all', more, 'seeall.png')]
    if row.startswith('genres_'):
        content = 'videos'
    else:
        content = 'movies' if kind == 'movie' or row.endswith('_movie') else 'tvshows' if row.endswith('_tv') or kind == 'tv' else 'videos'
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.addDirectoryItems(HANDLE, out, len(out))
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


# ------------------------------------------------------------------ "See all" (claude 20261129)
ROW_LIMIT = 20
PAGED = {'trending_movie': ('trending', 'movie'), 'trending_tv': ('trending', 'tv'), 'new_movie': ('new', 'movie'),
         'new_tv': ('new', 'tv'), 'because_movie': ('because', 'movie'), 'because_tv': ('because', 'tv')}
CAT_NAMES = {'foryou': 'For You', 'new': 'New', 'popular': 'Popular Now', 'best': 'Best of All Time'}
RES = 'special://home/addons/plugin.video.nf.home/resources/'


def row_title(row, labels):
    if row.startswith('because'):
        return labels.get('Because.%s' % ('Movie' if row.endswith('movie') else 'TV')) or 'Because you watched'
    return dict(ROW_NAMES).get(row, 'All titles')


def tile(label, url, pic, onclick=True):
    li = xbmcgui.ListItem(label=label, offscreen=True)
    li.getVideoInfoTag().setTitle(label)
    li.setProperty('nf.shortplot', ' ')
    li.setArt({'poster': RES + pic, 'thumb': RES + pic, 'icon': RES + pic})
    if onclick:   # from a home row: open the grid in the Videos window, Back returns to the row
        li.setProperty('nf.onclick', BASE + '?action=open_grid&u=' + q(url))
    return url, li, True


def see_all_url(row, kind, n, data):
    """Grid address for the See all tile at the end of a row, or None (row short enough, no more pages)."""
    if row in PAGED:
        src, k = PAGED[row]
        sid = (data.get('src') or {}).get(k) if src == 'because' else ''
        if src != 'because' or sid:
            return BASE + '?grid=%s&type=%s&id=%s&page=1&name=%s' % (src, k, sid, q(row_title(row, data.get('labels', {}))))
    if row == 'cat':
        lst = ARGS.get('list', 'popular')
        name = '%s · %s' % (CAT_NAMES.get(lst, ''), HOME.getProperty('NF.Genre.Name'))
        if lst in ('popular', 'new', 'best'):
            return BASE + '?grid=cat_%s&type=%s&id=%s&page=1&name=%s' % (lst, kind, ARGS.get('id', ''), q(name))
        if n > ROW_LIMIT:
            return BASE + '?row=cat&list=%s&type=%s&id=%s&all=1&name=%s' % (lst, kind, ARGS.get('id', ''), q(name))
        return None
    if n > ROW_LIMIT:   # Continue Watching, My List...: the whole list in one grid
        return BASE + '?row=%s&type=%s&all=1&name=%s' % (row, kind, q(row_title(row, data.get('labels', {}))))
    return None


def grid(src, kind, sid, page, name):
    from lib import grid_page
    items, more = grid_page(src, kind, sid, page)
    imdb_attach(items)
    out = []
    for it in items:
        try:
            out.append(make_item(it))
        except Exception as ex:
            log('grid item failed %s: %s' % (it.get('id'), ex), xbmc.LOGWARNING)
    if more:
        out.append(tile('Next page', BASE + '?grid=%s&type=%s&id=%s&page=%d&name=%s' % (src, kind, sid, page + 1, q(name)),
                        'nextpage.png', onclick=False))
    xbmcplugin.setPluginCategory(HANDLE, name + ('  ·  page %d' % page if page > 1 else ''))
    xbmcplugin.setContent(HANDLE, 'movies' if kind == 'movie' else 'tvshows')
    xbmcplugin.addDirectoryItems(HANDLE, out, len(out))
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
    if more:   # warm the cache for the next page while this one is on screen
        xbmc.executebuiltin('RunPlugin(%s?prefetch=%s&type=%s&id=%s&page=%d)' % (BASE, src, kind, sid, page + 1))


def root():
    labels = load_json(ROWS, {}).get('labels', {})
    items = []
    for row, name in ROW_NAMES:
        if row.startswith('picks'):
            name = '%s: %s' % (labels.get('Picks', 'Top Picks'), 'Movies' if row.endswith('movie') else 'TV Shows')
        elif row.startswith('because'):
            name = labels.get('Because.%s' % ('Movie' if row.endswith('movie') else 'TV')) or name
        li = xbmcgui.ListItem(label=name, offscreen=True)
        li.setArt({'icon': 'DefaultVideoPlaylists.png'})
        items.append((BASE + '?row=' + row, li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    xbmcplugin.endOfDirectory(HANDLE)


def dismiss(key):
    st = load_state()
    st['dismissed'][key] = time.time()
    save_json(STATE, st)
    bump_rev()


def ask_resume(kind, tmdb, s, e):
    """claude 20261208: ask "Resume / Start over" right at the click, not after Elementum has buffered.
    Returns the position in seconds to resume at (service.py seeks there once video starts), 'never' (from the
    start) or 'cancel'. Elementum always gets doresume=never, so it does not ask again after buffering."""
    try:
        from lib import history
        r = history().get(('movie', int(tmdb), 0, 0) if kind == 'movie' else ('tv', int(tmdb), int(s), int(e)))
    except Exception as ex:
        log('resume lookup failed: %s' % ex, xbmc.LOGWARNING)
        r = None
    if not r or not r.get('inprogress'):
        return 'never'
    pos = int(r['bm']['pos'])
    cover = HOME.getProperty('NF.Cover')
    HOME.clearProperty('NF.Cover')  # the cover would hide the dialog
    i = xbmcgui.Dialog().contextmenu(['Resume from %d:%02d:%02d' % (pos // 3600, pos % 3600 // 60, pos % 60),
                                      'Start from the beginning'])
    if cover and i >= 0:
        HOME.setProperty('NF.Cover', cover)
    return {0: str(pos), 1: 'never'}.get(i, 'cancel')


def fast_play(a):
    """claude 20261208: pick the torrent here (Torrentio, Burst rules, prefetched on the info page) and hand
    Elementum a magnet: skips Elementum's Burst run and one extra Python start (~8-10 s). Kodi resolves the
    returned plugin:// path again. Falls back to Elementum's own search when nothing fits."""
    kind = 'movie' if a['play'] == 'movie' else 'show'
    tmdb, s, e = a.get('id'), a.get('s'), a.get('e')
    if not HOME.getProperty('NF.Cover'):  # claude 20261208: row click (no skin Play button) - poster cover now
        for k, labels in (('poster', ('ListItem.Art(poster)', 'ListItem.Art(tvshow.poster)')),
                          ('fanart', ('ListItem.Art(fanart)', 'ListItem.Art(landscape)')),
                          ('clearlogo', ('ListItem.Art(clearlogo)', 'ListItem.Art(tvshow.clearlogo)')),
                          ('title', ('ListItem.TVShowTitle', 'ListItem.Title')), ('year', ('ListItem.Year',))):
            HOME.setProperty('NF.Load.' + k, next((v for v in map(xbmc.getInfoLabel, labels) if v), ''))
        HOME.setProperty('NF.Load.time', time.strftime('%H:%M:%S'))
        HOME.setProperty('NF.Cover', '1')
    resume = a.get('resume') or ask_resume(kind, tmdb, s, e)
    if resume == 'cancel':
        HOME.clearProperty('NF.Cover')
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
        return
    url = ''
    try:
        import sources
        sources.remember(kind, tmdb, s, e)
        x = sources.best(kind, tmdb, s, e)
        if x:
            url = sources.play_url(kind, tmdb, s, e, x)
            if resume.isdigit():
                HOME.setProperty('NF.ResumeAt', resume)
            else:
                HOME.clearProperty('NF.ResumeAt')
            sources.remember(kind, tmdb, s, e, x)
            log('fast play %s/%s: %s %s %.1f GB %d seeds, resume=%s' % (kind, tmdb, x['res'], x['name'], x['gb'], x['seeds'], resume))
            # claude 20261208: service.py retries with the next version if this magnet never resolves
            HOME.setProperty('NF.FastTry', json.dumps([sys.argv[0] + '?' + urllib.parse.urlencode(dict(a, resume=resume)), x['hash']]))
    except Exception as ex:
        log('fast play failed, Elementum search instead: %s' % ex, xbmc.LOGWARNING)
    if not url:
        url = EL + ('movie/%s/play' % tmdb if kind == 'movie' else 'show/%s/season/%s/episode/%s/play' % (tmdb, s, e))
    xbmcplugin.setResolvedUrl(HANDLE, True, xbmcgui.ListItem(path=url, offscreen=True))


action = ARGS.get('action')
if ARGS.get('play'):
    fast_play(ARGS)
elif action == 'dismiss':
    dismiss(ARGS['key'])
elif action == 'open_genre':
    if HANDLE >= 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    open_genre(ARGS.get('type', 'movie'), ARGS.get('id', '0'), ARGS.get('name', ''))
elif action == 'open_grid':
    if HANDLE >= 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    xbmc.executebuiltin('ActivateWindow(Videos,"%s",return)' % ARGS.get('u', ''))
elif action == 'pick_genre':
    if HANDLE >= 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    kind = 'tv' if ARGS.get('tab', '').lower().startswith('tv') else 'movie'
    tiles = (load_json(ROWS, {}).get('rows') or {}).get('genres_%s' % kind, [])
    if tiles:
        i = xbmcgui.Dialog().select('Categories', [t['title'] for t in tiles])
        if i >= 0:
            t = tiles[i]
            open_genre(kind, t['id'], '%s %s' % (t['title'], 'Movies' if kind == 'movie' else 'TV Shows'))
elif action == 'help':
    xbmcgui.Dialog().ok('My List', 'Press Menu (or hold OK) on any movie or show and choose "My List: add / remove".\n'
                                   'Choose "Not interested" to stop seeing a title in your picks.')
    xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
elif action == 'rebuild':
    xbmc.executebuiltin('NotifyAll(%s,rebuild)' % 'plugin.video.nf.home')
elif ARGS.get('prefetch'):   # background warm-up of the next grid page (started by grid())
    from lib import grid_page
    grid_page(ARGS['prefetch'], ARGS.get('type', 'movie'), ARGS.get('id', ''), int(ARGS.get('page', '2') or 2))
elif ARGS.get('grid'):
    grid(ARGS['grid'], ARGS.get('type', 'movie'), ARGS.get('id', ''), int(ARGS.get('page', '1') or 1), ARGS.get('name', ''))
elif ARGS.get('row'):
    list_row(ARGS['row'], ARGS.get('type', ''))
else:
    root()
