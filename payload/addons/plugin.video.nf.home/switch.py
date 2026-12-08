# plugin.video.nf.home - "Other Source" button in the player menu (claude 20261208).
# Pauses the movie and opens a side panel with other versions (sources.py: Torrentio + Burst rules).
# Back closes the panel and resumes. A pick stops the old stream, drops its torrent,
# plays the new one through Elementum (/play?uri=magnet) and seeks back to the same minute.
import json, re, threading, time
from urllib.parse import parse_qsl, urlsplit
from urllib.request import urlopen
import xbmc, xbmcaddon, xbmcgui
import sources

ADDON_PATH = xbmcaddon.Addon('plugin.video.nf.home').getAddonInfo('path')
HOME = xbmcgui.Window(10000)
RX = re.compile(r'plugin://plugin\.video\.elementum/(?:library/play/)?(movie|show)/(\d+)(?:/season/(\d+)/episode/(\d+))?')
EL_API = 'http://127.0.0.1:65220/torrents/'
PER_RES = 3   # versions shown per resolution


def log(msg):
    xbmc.log('[nf.home switch] %s' % msg, xbmc.LOGINFO)


def playing_path():
    """The plugin:// path Kodi started (Player.GetItem 'file'), else the resolved file."""
    req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GetItem', 'params': {'playerid': 1, 'properties': ['file']}}
    try:
        path = json.loads(xbmc.executeJSONRPC(json.dumps(req)))['result']['item'].get('file', '')
    except Exception:
        path = ''
    return path or xbmc.getInfoLabel('Player.FilenameAndPath')


def what_plays(player):
    """('movie', tmdb, None, None) or ('show', tmdb, season, episode), else None."""
    path = playing_path()
    if ':65220/files/' in path and sources.remembered():   # fast Play / an earlier switch: Kodi only knows the stream URL
        return sources.remembered()
    m = RX.search(path)
    if m and (m.group(1) == 'movie' or m.group(4)):
        return m.groups()
    q = dict(parse_qsl(urlsplit(path).query))
    if q.get('play') == 'movie' or q.get('type') == 'movie':          # nf.home fast Play / our own switch
        tmdb = q.get('id') or q.get('tmdb')
        if tmdb:
            return ('movie', tmdb, None, None)
    if q.get('play') == 'episode' and q.get('id'):
        return ('show', q['id'], q.get('s'), q.get('e'))
    if q.get('type') == 'episode' and q.get('show'):
        return ('show', q['show'], q.get('season'), q.get('episode'))
    tag = player.getVideoInfoTag()
    if tag.getMediaType() == 'movie' and tag.getUniqueID('tmdb').isdigit():
        return ('movie', tag.getUniqueID('tmdb'), None, None)
    return None


def active_hashes():
    try:
        return [t['id'].lower() for t in sources.http_json(EL_API + 'list', 5)]
    except Exception:
        return []


def drop_torrents():
    """Remove Elementum's active torrents now (memory storage, nothing on disk; a plain stop waits ~10 s)."""
    for h in active_hashes():
        try:
            urlopen(EL_API + 'delete/%s?files=false' % h, timeout=10).read()
            log('dropped %s' % h)
        except Exception as e:
            log('drop failed: %s' % e)


class Panel(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kw):
        super().__init__()
        self.what, self.heading = kw['what'], kw['heading']
        self.items, self.choice, self.done = [], None, set()

    def onInit(self):
        self.getControl(11).setLabel(self.heading)
        threading.Thread(target=self.fill, daemon=True).start()

    def fill(self):
        kind, tmdb, season, episode = self.what
        try:
            imdb = xbmc.getInfoLabel('VideoPlayer.IMDBNumber') if kind == 'movie' else ''
            items = sources.candidates(kind, sources.streams(kind, tmdb, season, episode, imdb), auto=False)
        except Exception as e:
            log('torrentio failed: %s' % e)
            items = []
        # claude 20261208: versions already played for this title stay in the list (marked, can be picked again)
        done = sources.played() if HOME.getProperty('NF.PlayedKey') == HOME.getProperty('NF.Playing') else []
        self.done = {p['hash'] for p in done}
        items = sorted(done + [x for x in items if x['hash'] not in self.done],
                       key=lambda x: sources.RES_ORDER.get(x['res'], 9))  # stable: played first within its resolution
        per = {}
        for x in items:
            if per.get(x['res'], 0) < PER_RES:
                per[x['res']] = per.get(x['res'], 0) + 1
                self.items.append(x)
        if not self.items:
            self.getControl(10).setLabel('No other versions found')
            return
        playing = set(active_hashes())
        lis = []
        for x in self.items:
            li = xbmcgui.ListItem('4K' if x['res'] in ('4k', '2160p') else x['res'],
                                  ' · '.join(p for p in (x['src'], '%.1f GB' % x['gb']) if p))
            li.setProperty('health', 'hi' if x['seeds'] >= 100 else 'mid')
            li.setProperty('current', '1' if x['hash'] in playing else '')
            li.setProperty('played', '1' if x['hash'] in self.done and x['hash'] not in playing else '')
            lis.append(li)
        self.getControl(10).setVisible(False)
        self.getControl(100).addItems(lis)
        self.setFocusId(100)

    def onClick(self, cid):
        if cid == 100 and self.items:
            x = self.items[self.getControl(100).getSelectedPosition()]
            if x['hash'] not in active_hashes():
                self.choice = x
            self.close()


class Watch(xbmc.Player):
    started = False

    def onAVStarted(self):
        self.started = True


def main():
    player, mon = Watch(), xbmc.Monitor()
    if not player.isPlayingVideo():
        return
    what = what_plays(player)
    if not what:
        xbmcgui.Dialog().notification('Other Source', 'Not an Elementum movie or episode', xbmcgui.NOTIFICATION_WARNING, 4000)
        log('no tmdb id in %s' % playing_path())
        return
    paused_by_us = not xbmc.getCondVisibility('Player.Paused')
    if paused_by_us:
        player.pause()
    pos = player.getTime()
    heading = xbmc.getInfoLabel('VideoPlayer.Title')
    if what[0] == 'show':
        heading = '%s · S%sE%s' % (xbmc.getInfoLabel('VideoPlayer.TVShowTitle'), what[2], what[3])
    panel = Panel('nf_sources.xml', ADDON_PATH, 'Default', '1080i', what=what, heading=heading)
    panel.doModal()
    x = panel.choice
    del panel
    if not x:
        if paused_by_us and xbmc.getCondVisibility('Player.Paused'):
            player.pause()
        return
    log('switch at %.0fs -> %s %s %.1f GB %s seeds' % (pos, x['res'], x['name'], x['gb'], x['seeds']))
    xbmcgui.Dialog().notification('Switching version', '%s · %.1f GB' % (x['res'], x['gb']), xbmcgui.NOTIFICATION_INFO, 4000)
    HOME.setProperty('NF.Switching', '1')  # service.py: no jump back to the menu, no rows rebuild on this stop
    # claude 20261208: poster cover (skin Custom_1193_NFCover.xml) instead of the menu until the new version plays
    for k in ('poster', 'fanart', 'clearlogo'):
        HOME.setProperty('NF.Load.' + k, xbmc.getInfoLabel('Player.Art(%s)' % k) or HOME.getProperty('NF.Load.' + k))
    HOME.setProperty('NF.Load.title', heading)
    HOME.setProperty('NF.Load.time', time.strftime('%H:%M:%S'))
    HOME.setProperty('NF.Cover', '1')
    try:
        player.stop()
        for _ in range(100):
            if not player.isPlaying() or mon.waitForAbort(0.1):
                break
        drop_torrents()
        sources.remember(*what, x=x)
        xbmc.executebuiltin('PlayMedia(%s)' % sources.play_url(*what, x))
        mon.waitForAbort(3)
    finally:
        HOME.clearProperty('NF.Switching')
    for _ in range(600):  # buffering, at most 5 minutes
        if mon.waitForAbort(0.5):
            return
        if player.started:
            break
    else:
        return
    xbmc.sleep(1500)
    if pos > 60 and player.isPlayingVideo() and player.getTime() < pos - 30:
        player.seekTime(pos - 5)
        log('resumed at %.0fs' % (pos - 5))


main()
