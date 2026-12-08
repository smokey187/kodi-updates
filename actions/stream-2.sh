#!/bin/sh
# One-time (claude 20261208): same playback settings as the master box, also where they were changed by hand.
# - Elementum: give up on a magnet that does not resolve after 20 s (was 60 s); nf.home then tries the next version
# - Burst: skip burned-in subs, dubbed / foreign audio and audio-description releases
LOG=/storage/.kodi/temp/smoke-action-stream-2.log
exec >"$LOG" 2>&1
set -x
E=/storage/.kodi/userdata/addon_data/plugin.video.elementum/settings.xml
B=/storage/.kodi/userdata/addon_data/script.elementum.burst/settings.xml
BLOCK='hc, hcsub, hardsub, hardsubs, hardsubbed, hardcoded, hard.?coded, korsub, kor.?sub, dubbed, dub, audio.?description, ita, rus, ukr, french, truefrench, vff, vfq, latino, castellano, spanish, hindi, tamil, telugu, german'
setting() {  # file id value
  sed -i "s#<setting id=\"$2\"[^>]*>[^<]*</setting>#<setting id=\"$2\">$3</setting>#; s#<setting id=\"$2\"[^>]*/>#<setting id=\"$2\">$3</setting>#" "$1"
  grep -q "id=\"$2\"" "$1" || sed -i "s#</settings>#    <setting id=\"$2\">$3</setting>\n</settings>#" "$1"
}
systemctl stop kodi
sleep 3
if [ -f "$E" ]; then
  cp -p "$E" "$E.bak-stream-2"
  setting "$E" magnet_resolve_timeout 20
fi
if [ -f "$B" ]; then
  cp -p "$B" "$B.bak-stream-2"
  setting "$B" additional_filters true
  setting "$B" block "$BLOCK"
fi
systemctl start kodi
grep -o '<setting id="magnet_resolve_timeout"[^<]*' "$E"
grep -o '<setting id="\(additional_filters\|block\)"[^<]*' "$B"
echo done
