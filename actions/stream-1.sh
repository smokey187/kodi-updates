#!/bin/sh
# One-time: fresh, stable stream picking.
# - Elementum: do not reuse the torrent chosen earlier for a title (every play searches again, so the
#   Burst 4K rule - movie <= 6 GB / episode <= 2.5 GB with >= 25 seeds, else 1080p - always applies)
# - Burst: movies up to 6 GB
# - Elementum: clear its cache (old picks)
LOG=/storage/.kodi/temp/smoke-action-stream-1.log
exec >"$LOG" 2>&1
set -x
E=/storage/.kodi/userdata/addon_data/plugin.video.elementum/settings.xml
B=/storage/.kodi/userdata/addon_data/script.elementum.burst/settings.xml
systemctl stop kodi
sleep 3
if [ -f "$E" ]; then
  cp -p "$E" "$E.bak-stream-1"
  sed -i 's#<setting id="use_cache_selection"[^>]*>[^<]*</setting>#<setting id="use_cache_selection">false</setting>#' "$E"
  grep -q 'id="use_cache_selection"' "$E" || sed -i 's#</settings>#    <setting id="use_cache_selection">false</setting>\n</settings>#' "$E"
fi
if [ -f "$B" ]; then
  cp -p "$B" "$B.bak-stream-1"
  sed -i 's#<setting id="max_size_movies"[^>]*>[^<]*</setting>#<setting id="max_size_movies">6</setting>#' "$B"
fi
systemctl start kodi
# Elementum's own cache (old picks): ask its API once it is up
i=0
while [ $i -lt 60 ]; do
  if curl -s -o /dev/null -m 5 http://127.0.0.1:65220/; then
    curl -s -m 30 'http://127.0.0.1:65220/cmd/cache/clear_cache' >/dev/null
    echo "cache cleared"
    break
  fi
  sleep 5
  i=$((i+1))
done
grep -o '<setting id="use_cache_selection"[^<]*' "$E"
grep -o '<setting id="max_size_movies"[^<]*' "$B"
echo done
