# plugin.video.nf.home - Back while a video plays full screen (claude 20261208, keymap nf_back.xml).
# Pauses and opens a small side panel (nf_exit.xml): Keep watching / Exit, instead of leaving the movie.
# Live TV keeps Kodi's normal Back (leave full screen).
import xbmc, xbmcaddon, xbmcgui


class Ask(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kw):
        super().__init__()
        self.title, self.exit = kw['title'], False

    def onInit(self):
        self.getControl(11).setLabel(self.title)

    def onClick(self, cid):
        self.exit = cid == 202
        self.close()


import sys

p = xbmc.Player()
if not p.isPlayingVideo() or xbmc.getCondVisibility('VideoPlayer.Content(livetv)'):
    if 'stop' in sys.argv[1:]:  # remote Stop key (keymap): plain stop for live TV
        p.stop()
    else:
        xbmc.executebuiltin('Action(FullScreen)')
else:
    paused_by_us = not xbmc.getCondVisibility('Player.Paused')
    if paused_by_us:
        p.pause()
    title = xbmc.getInfoLabel('VideoPlayer.Title')
    if xbmc.getInfoLabel('VideoPlayer.TVShowTitle'):
        title = '%s · S%sE%s' % (xbmc.getInfoLabel('VideoPlayer.TVShowTitle'),
                                 xbmc.getInfoLabel('VideoPlayer.Season'), xbmc.getInfoLabel('VideoPlayer.Episode'))
    ask = Ask('nf_exit.xml', xbmcaddon.Addon('plugin.video.nf.home').getAddonInfo('path'), 'Default', '1080i', title=title)
    ask.doModal()
    leave = ask.exit
    del ask
    if leave:
        p.stop()
    elif paused_by_us and xbmc.getCondVisibility('Player.Paused'):
        p.pause()
