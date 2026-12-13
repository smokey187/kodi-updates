# plugin.video.nf.home - background service: rebuilds the home rows at start-up, every 6 hours,
# and shortly after something stops playing (so Continue Watching / picks follow what you watch).
import json, os, re, threading, time, urllib.parse, urllib.request
import xbmc, xbmcgui
from lib import HOME, ROWS, RX_MOVIE, RX_EP, PROFILE, TMDb, load_json, publish_labels, rebuild, log

EVERY = 6 * 3600
PLAY = re.compile(r'/(play|links)(/|\?|$)')


class Mon(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.due = time.time() + 120         # first build 2 minutes after start-up, when the other add-ons have loaded

    def onNotification(self, sender, method, data):
        if 'rebuild' in method and 'nf.home' in (sender + method):
            self.due = min(self.due, time.time() + 1)


def _rpc(method, **params):
    return json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}))).get('result') or {}


def _title_of_playing():
    """('movie'|'tv', tmdb id) of the Elementum / nf.home item playing, else None."""
    path = (_rpc('Player.GetItem', playerid=1, properties=['file']).get('item') or {}).get('file', '')
    if ':65220/files/' in path:   # fast Play / Other Source: Kodi only knows the stream URL, sources.remember() kept the title
        try:
            kind, tmdb = json.loads(HOME.getProperty('NF.Playing'))[:2]
            return ('movie' if kind == 'movie' else 'tv'), tmdb
        except ValueError:
            pass
    m = RX_MOVIE.search(path)
    if m:
        return 'movie', m.group(1)
    m = RX_EP.search(path)
    if m:
        return 'tv', m.group(1)
    if 'plugin.video.elementum/play?' in path:   # "Other Source" / fast Play magnet
        q = dict(urllib.parse.parse_qsl(path.split('?', 1)[1]))
        if q.get('type') == 'movie' and q.get('tmdb'):
            return 'movie', q['tmdb']
        if q.get('show'):
            return 'tv', q['show']
    return None


def playing_key():
    """'movie:<tmdb>' or 'episode:<tmdb>:<s>:<e>' of the Elementum / nf.home item playing, else None."""
    try:
        kind, tmdb, s, e = json.loads(HOME.getProperty('NF.Playing'))
        return 'movie:%s' % tmdb if kind == 'movie' else 'episode:%s:%s:%s' % (tmdb, int(s), int(e))
    except (ValueError, TypeError):
        pass
    path = (_rpc('Player.GetItem', playerid=1, properties=['file']).get('item') or {}).get('file', '')
    m = RX_MOVIE.search(path)
    if m:
        return 'movie:%s' % m.group(1)
    m = RX_EP.search(path)
    if m:
        return 'episode:%s:%s:%s' % m.groups()
    t = _title_of_playing()  # Elementum /play?type=movie&tmdb= links
    return 'movie:%s' % t[1] if t and t[0] == 'movie' else None


WATCHED = os.path.join(PROFILE, 'watched.json')


def mark_watched(key):
    """claude 20261208: remember a finished title on this box (watched.json, never cleared: nf.home rows show it
    as watched at once) and tell Elementum (its lists / Trakt) right away instead of waiting for Trakt sync."""
    try:
        w = load_json(WATCHED, {})
        w[key] = int(time.time())
        with open(WATCHED, 'w') as f:
            json.dump(w, f)
        p = key.split(':')
        route = 'movie/%s/watched' % p[1] if p[0] == 'movie' else 'show/%s/season/%s/episode/%s/watched' % tuple(p[1:])
        urllib.request.urlopen('http://127.0.0.1:65220/' + route, timeout=15).read()
        log('watched: %s (local + Elementum)' % key)
    except Exception as ex:
        log('watched %s: %s' % (key, ex), xbmc.LOGWARNING)


def english_audio():
    """claude 20261208: Elementum releases can start on a dub (e.g. CZ/EN) or an audio-description track.
    When the title's original language is English: switch to the English track, a normal one before an
    audio-description (impaired) one. Titles whose original language is not English are left alone."""
    xbmc.sleep(2000)
    try:
        title = _title_of_playing()
        if not title:
            return
        props = _rpc('Player.GetProperties', playerid=1, properties=['audiostreams', 'currentaudiostream'])
        streams, cur = props.get('audiostreams') or [], props.get('currentaudiostream') or {}
        eng = [s for s in streams if s.get('language') in ('eng', 'en')]
        if not eng or len(streams) < 2:
            return
        best = sorted(eng, key=lambda s: (bool(s.get('isimpaired')), not s.get('isdefault'), -int(s.get('channels') or 0)))[0]
        if best['index'] == cur.get('index') or (cur.get('language') in ('eng', 'en') and not cur.get('isimpaired')):
            return
        d = TMDb(cache_path=os.path.join(PROFILE, 'lang_cache.json')).get('%s/%s' % title, 30 * 86400)
        if (d or {}).get('original_language') != 'en':
            log('audio: %s/%s original language %s - kept' % (title + ((d or {}).get('original_language'),)))
            return
        xbmc.Player().setAudioStream(best['index'])
        log('audio: %s/%s switched %s%s -> English track %d' % (title[0], title[1], cur.get('language'),
                                                               ' (impaired)' if cur.get('isimpaired') else '', best['index']))
    except Exception as ex:
        log('audio check failed: %s' % ex, xbmc.LOGWARNING)
    english_subs()


def english_subs():
    """claude 20261208: English subtitles on at the start of every video (a normal track before forced /
    hearing-impaired ones). Videos without an English subtitle track are left alone."""
    try:
        if xbmc.getCondVisibility('VideoPlayer.Content(livetv)'):
            return
        props = _rpc('Player.GetProperties', playerid=1, properties=['subtitles', 'currentsubtitle', 'subtitleenabled'])
        eng = [s for s in props.get('subtitles') or [] if s.get('language') in ('eng', 'en')]
        if not eng:
            return
        best = sorted(eng, key=lambda s: (bool(s.get('isforced')), bool(s.get('isimpaired'))))[0]
        cur = props.get('currentsubtitle') or {}
        if props.get('subtitleenabled') and cur.get('index') == best['index']:
            return
        p = xbmc.Player()
        p.setSubtitleStream(best['index'])
        p.showSubtitles(True)
        log('subs: English track %d on' % best['index'])
    except Exception as ex:
        log('subtitle check failed: %s' % ex, xbmc.LOGWARNING)


END_GUARD = 90  # claude 20261208: seconds before the end that a seek / fast-forward may not pass


def end_guard(player):
    """A fast seek or fast-forward into the last seconds ended the movie (and jumped to the menu): stop at
    END_GUARD seconds before the end instead. Normal playback still runs to the natural end."""
    try:
        total = player.getTotalTime()
        if total < 10 * 60:
            return
        if xbmc.getCondVisibility('Player.Forwarding') and player.getTime() > total - END_GUARD - 60:
            _rpc('Player.SetSpeed', playerid=1, speed=1)
            log('end guard: fast-forward stopped near the end')
    except Exception:
        pass


class Player(xbmc.Player):
    def __init__(self, mon):
        super().__init__()
        self.mon = mon
        self.origin = ''      # claude 20261208: menu playback started from ('home' or a Videos folder path)
        self.last_menu = ''   # kept by the main loop while nothing plays
        self.key, self.pos, self.total = None, 0, 0   # claude 20261208: for the local "watched" mark

    def onAVStarted(self):
        self.origin = self.last_menu
        self.key, self.pos, self.total = playing_key(), 0, 0
        at = HOME.getProperty('NF.ResumeAt')  # claude 20261208: "Resume from" picked at the click (default.py)
        if at:
            HOME.clearProperty('NF.ResumeAt')
            try:
                self.seekTime(max(0, int(at) - 5))
                log('resumed at %ss' % at)
            except Exception as ex:
                log('resume seek failed: %s' % ex, xbmc.LOGWARNING)
        threading.Thread(target=english_audio, daemon=True).start()

    def onPlayBackSeek(self, time_ms, offset_ms):
        try:
            total = self.getTotalTime()
            t, pre = time_ms / 1000.0, (time_ms - offset_ms) / 1000.0
            if total < 10 * 60 or offset_ms <= 0:
                return
            if pre < total - END_GUARD:
                limit = total - END_GUARD
            else:  # claude 20261208: inside the last 90 s only 10 s steps, and never past 10 s before the end
                limit = min(pre + 10, total - 10)
            if t > limit + 1:
                self.seekTime(limit)
                log('end guard: seek to %.0fs pulled back to %.0fs' % (t, limit))
        except Exception:
            pass

    def _back_home(self):
        """After playback ends Kodi can land in a stuck Elementum 'Loading' play folder: go back to the menu it started from."""
        origin, self.origin = self.origin, ''
        if not origin or xbmcgui.Window(10000).getProperty('NF.Switching'):  # claude 20261208: Other Source button
            return
        xbmc.sleep(1500)
        if self.isPlaying():
            return
        path = xbmc.getInfoLabel('Container.FolderPath')
        if xbmc.getCondVisibility('Window.IsActive(Videos)') and 'plugin.video.elementum' in path and path != origin:
            log('playback ended in an Elementum play folder - back to %s' % origin)
            if origin == 'home':
                xbmc.executebuiltin('ActivateWindow(Home)')
            else:
                xbmc.executebuiltin('Container.Update("%s",replace)' % origin)

    def _soon(self):
        if xbmcgui.Window(10000).getProperty('NF.Switching'):  # claude 20261208: no CPU-heavy rebuild while Other Source searches
            return
        HOME.clearProperty('NF.Playing')   # title kept by sources.remember() for this playback only
        HOME.clearProperty('NF.SourceSize')
        self.mon.due = min(self.mon.due, time.time() + 8)

    def _watched(self, ended):
        key, self.key = getattr(self, 'key', None), None
        if key and (ended or (self.total and self.pos / self.total >= 0.9)):
            threading.Thread(target=mark_watched, args=(key,), daemon=True).start()

    def onPlayBackStopped(self):
        self._watched(False)
        self._soon()
        self._back_home()

    def onPlayBackEnded(self):
        self._watched(True)
        self._soon()
        self._back_home()


class Prefetch:
    """claude 20261208: when a fast-Play item stays focused 2 s (row or info page), fetch its Torrentio list in
    the background so Play only has to pick (sources.py cache, 20 min)."""
    RX = re.compile(r'plugin://plugin\.video\.nf\.home/\?play=(movie|episode)&id=(\d+)(?:&s=(\d+)&e=(\d+))?')

    def __init__(self):
        self.last, self.seen, self.done = '', 0, {}

    def tick(self):
        path = xbmc.getInfoLabel('ListItem.FileNameAndPath')
        if path != self.last:
            self.last, self.seen = path, 0
            return
        self.seen += 1
        m = self.RX.match(path)
        if self.seen != 2 or not m or time.time() - self.done.get(path, 0) < 15 * 60:
            return
        self.done[path] = time.time()
        kind, tmdb, s, e = m.groups()
        threading.Thread(target=self._fetch, args=('movie' if kind == 'movie' else 'show', tmdb, s, e), daemon=True).start()

    @staticmethod
    def _fetch(kind, tmdb, s, e):
        try:
            import sources
            sources.streams(kind, tmdb, s, e)
        except Exception as ex:
            log('prefetch %s/%s failed: %s' % (kind, tmdb, ex), xbmc.LOGWARNING)


prefetch = Prefetch()


class Retry:
    """claude 20261208: a fast-Play magnet that never resolves (dead torrent, stale Torrentio seed count) ends in
    Kodi's 'Playback failed' dialog. Close it, mark the hash bad and play the title again: fast_play then picks
    the next version. At most MAX tries per title."""
    MAX = 2

    def __init__(self):
        self.url, self.n, self.pending = '', 0, None

    def tick(self, player):
        # the failed Play() call is still on Kodi's stack while its OK dialog is open: a PlayMedia started then
        # runs nested and gets closed when that stack unwinds (film opened, stopped 0.4 s later). Replay only
        # once the dialog is gone.
        if self.pending:
            if not xbmc.getCondVisibility('Window.IsVisible(okdialog)') and time.time() >= self.pending[1]:
                HOME.setProperty('NF.Cover', '1')
                xbmc.executebuiltin('PlayMedia(%s)' % self.pending[0])
                self.pending = None
            return
        cur = HOME.getProperty('NF.FastTry')
        if not cur:
            return
        if player.isPlayingVideo():
            HOME.clearProperty('NF.FastTry')
            self.url, self.n = '', 0
            return
        if not xbmc.getCondVisibility('Window.IsVisible(okdialog)'):
            return
        url, h = json.loads(cur)
        HOME.clearProperty('NF.FastTry')
        import sources
        HOME.setProperty('NF.BadHashes', json.dumps((sources.bad_hashes() + [h])[-50:]))
        self.n = self.n + 1 if url == self.url else 1
        self.url = url
        if self.n > self.MAX:
            log('retry: %s - no version answered, giving up' % url)
            HOME.clearProperty('NF.ResumeAt')
            return
        xbmc.executebuiltin('Dialog.Close(okdialog,true)')
        log('retry %d: %s did not resolve, next version' % (self.n, h))
        xbmcgui.Dialog().notification('Source not responding', 'Trying another version…', xbmcgui.NOTIFICATION_INFO, 4000)
        self.pending = (url, time.time() + 1.5)


retry = Retry()


class Cover:
    """claude 20261208: the skin shows a poster cover (Custom_1193_NFCover.xml) the moment Play is pressed, while
    NF.Cover is set; it hides itself once video plays. Clear it when Elementum's loading screen came and went
    without playback (Back / failed), or when nothing happened at all."""
    def __init__(self):
        self.t0 = self.seen = 0

    def tick(self, player):
        if not HOME.getProperty('NF.Cover'):
            self.t0 = self.seen = 0
            return
        now = time.time()
        if HOME.getProperty('NF.Switching'):  # Other Source: old stream still stopping, wait for the new one
            self.t0 = now
            return
        self.t0 = self.t0 or now
        if xbmc.getCondVisibility('Window.IsVisible(nf_loading.xml)'):
            self.seen = now
        if (player.isPlayingVideo() or now - self.t0 > 120 or (self.seen and now - self.seen > 4)
                or (not self.seen and now - self.t0 > 45)):
            HOME.clearProperty('NF.Cover')


cover = Cover()


def main():
    mon = Mon()
    player = Player(mon)
    publish_labels(load_json(ROWS, {}).get('labels', {}))  # labels right away from the last build
    try:  # claude 20261208: titles Kodi already saw to the end go into the local watched list too
        from lib import history
        w = load_json(WATCHED, {})
        n = len(w)
        for r in history().values():
            if r.get('finished'):
                w.setdefault('movie:%d' % r['id'] if r['k'] == 'movie' else 'episode:%d:%d:%d' % (r['id'], r['s'], r['e']),
                             int(r['played_ts'] or r['ts'] or 0))
        if len(w) > n:
            with open(WATCHED, 'w') as f:
                json.dump(w, f)
            log('watched: %d titles from Kodi history' % (len(w) - n))
    except Exception as ex:
        log('watched seed failed: %s' % ex, xbmc.LOGWARNING)
    try:  # claude 20261209: IMDb ratings database (weekly) + IMDb ids of the home rows, in the background
        import imdb
        threading.Thread(target=imdb.loop, args=(mon, player), daemon=True).start()
    except Exception as ex:
        log('imdb thread failed: %s' % ex, xbmc.LOGWARNING)
    first = True
    while not mon.abortRequested():
        if time.time() >= mon.due and not player.isPlayingVideo():
            try:
                # claude 20261130: no forced reload after start-up any more (it flashed an empty "My List" row with a
                # spinner and moved the focus ~2 minutes after boot); rows only reload when their content changed
                rebuild(wait=0)
                first = False
            except Exception as ex:
                log('rebuild failed: %s' % ex, xbmc.LOGERROR)
            mon.due = time.time() + EVERY
        cover.tick(player)
        retry.tick(player)
        if player.isPlayingVideo():
            end_guard(player)
            try:  # last position, for the "watched" mark when it is stopped near the end
                player.pos, player.total = player.getTime(), player.getTotalTime()
            except Exception:
                pass
        if not player.isPlaying():
            prefetch.tick()
            if xbmc.getCondVisibility('Window.IsVisible(Home) + !Window.IsVisible(Videos)'):
                player.last_menu = 'home'
            elif xbmc.getCondVisibility('Window.IsActive(Videos)'):
                path = xbmc.getInfoLabel('Container.FolderPath')
                if path and not PLAY.search(path):   # a play/links URL is not a menu
                    player.last_menu = path
        if mon.waitForAbort(1):
            break


main()
