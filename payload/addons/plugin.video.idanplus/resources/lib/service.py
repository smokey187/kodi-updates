# NF boot priority (claude 20261115): let Elementum start first so the home rows fill quickly
def _nf_wait_for_elementum(limit=45):
    import socket, time, xbmc
    mon, t0 = xbmc.Monitor(), time.time()
    while time.time() - t0 < limit and not mon.abortRequested():
        try:
            socket.create_connection(('127.0.0.1', 65220), 1).close()
            return
        except Exception:
            mon.waitForAbort(1)
_nf_wait_for_elementum()
# /NF boot priority

import xbmc
import common

channelID = u'ללא'
channels = None
is_startup_ch = common.Addon.getSettingBool("is_startup_ch")
is_startup_rd = common.Addon.getSettingBool("is_startup_rd")

if is_startup_ch:	
	channels = common.GetChannels('tv')
	channelID = common.Addon.getSettingString("startup_ch")
elif is_startup_rd:	
	channels = common.GetChannels('radio')
	channelID = common.Addon.getSettingString("startup_rd")

if channelID != u'ללא' and channels is not None:
	chanID = None
	for chID, ch in channels:
		if chID == channelID: 
			chanID = chID
			break
	if chanID is not None:
		autoplayCommand = 'PlayMedia(plugin://plugin.video.idanplus/?mode=5&url={0})'.format(channelID)
		xbmc.executebuiltin(autoplayCommand)

refreshCommand = 'RunPlugin(plugin://plugin.video.idanplus/?mode=7)'
xbmc.executebuiltin(refreshCommand)
xbmc.executebuiltin('AlarmClock(idanplus,{0},12:00:00,silent,loop)'.format(refreshCommand))

# claude 20261117: keep mako live tickets fresh so channel 12 & co. open fast
def _keshet_prewarm():
	import sys, os
	root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
	if root not in sys.path:
		sys.path.insert(0, root)
	mon = xbmc.Monitor()
	if mon.waitForAbort(60):
		return
	while True:
		try:
			from resources.lib import keshet
			keshet.PrewarmLiveTickets()
		except Exception as ex:
			xbmc.log('idanplus prewarm: {0}'.format(ex), xbmc.LOGWARNING)
		if mon.waitForAbort(600):
			return
import threading
threading.Thread(target=_keshet_prewarm, name='idanplus-prewarm', daemon=True).start()

# follow the watch history of episodes played from the lists (event-driven; see watch_tracker)
import watch_tracker
watch_tracker.run(common.profileDir, common.Addon.getAddonInfo('path'), common.AddonID, lambda module: common.GetAddonSetting('{0}_res'.format(module)), read_setting=common.GetAddonSetting)