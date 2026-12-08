#!/bin/sh
# One-time: Elementum's manual source list ("Other Source" button) failed with
# "XML File for Window is missing": the extra skins/Default/1080i folder (nf_loading.xml)
# made Kodi look for DialogSelectLarge.xml there. nf_loading.xml now lives in skins/NF/1080i.
LOG=/storage/.kodi/temp/smoke-action-links-1.log
exec >"$LOG" 2>&1
set -x
D=/storage/.kodi/addons/plugin.video.elementum/resources/skins/Default/1080i
[ -f /storage/.kodi/addons/plugin.video.elementum/resources/skins/NF/1080i/nf_loading.xml ] && rm -rf "$D"
exit 0
