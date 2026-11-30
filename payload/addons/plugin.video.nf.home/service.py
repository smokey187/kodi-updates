# plugin.video.nf.home - background service: rebuilds the home rows at start-up, every 6 hours,
# and shortly after something stops playing (so Continue Watching / picks follow what you watch).
import time
import xbmc, xbmcgui
from lib import ROWS, load_json, publish_labels, rebuild, log

EVERY = 6 * 3600


class Mon(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.due = time.time() + 120         # first build 2 minutes after start-up, when the other add-ons have loaded

    def onNotification(self, sender, method, data):
        if 'rebuild' in method and 'nf.home' in (sender + method):
            self.due = min(self.due, time.time() + 1)


class Player(xbmc.Player):
    def __init__(self, mon):
        super().__init__()
        self.mon = mon
        self.from_home = False
        self.home_seen = False

    def onAVStarted(self):
        # claude 20261130: was Home (or a dialog over it) on screen just before playback? (main loop keeps home_seen)
        self.from_home = self.home_seen

    def _back_home(self):
        """After a title started from Home ends, Kodi can land in an empty Elementum 'Loading' list: go back home."""
        if not self.from_home:
            return
        self.from_home = False
        xbmc.sleep(1500)
        if self.isPlaying():
            return
        if xbmc.getCondVisibility('Window.IsActive(Videos)') and 'plugin.video.elementum' in xbmc.getInfoLabel('Container.FolderPath'):
            log('playback from Home ended in the Elementum list - going back home')
            xbmc.executebuiltin('ActivateWindow(Home)')

    def _soon(self):
        self.mon.due = min(self.mon.due, time.time() + 8)

    def onPlayBackStopped(self):
        self._soon()
        self._back_home()

    def onPlayBackEnded(self):
        self._soon()
        self._back_home()


def main():
    mon = Mon()
    player = Player(mon)
    publish_labels(load_json(ROWS, {}).get('labels', {}))  # labels right away from the last build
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
        if not player.isPlaying():
            player.home_seen = bool(xbmc.getCondVisibility('Window.IsVisible(Home) + !Window.IsVisible(Videos)'))
        if mon.waitForAbort(1):
            break


main()
