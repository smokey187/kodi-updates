#!/bin/sh
# One-time: master-box settings that Publish does not carry:
#  - TV switches to the box input when the box wakes (CEC activate_source)
#  - Burst: 4K movies up to 10 GB (max_size_movies)
#  - Live TV groups in Kodi's own guide (פולין, חדשות, ספורט, מוזיקה, טבע ורגיעה, טיולים ואופנה)
#  - hang logger (/storage/.config/hangwatch.sh, started from autostart.sh at boot)
# Safe to run twice. Backups: *.bak-sync-1
LOG=/storage/.kodi/temp/smoke-action-sync-1.log
exec >"$LOG" 2>&1
set -x
U=/storage/.kodi/userdata

systemctl stop kodi
sleep 3

# CEC
for f in $U/peripheral_data/cec_*.xml; do
    [ -f "$f" ] || continue
    cp -p "$f" "$f.bak-sync-1"
    sed -i 's#<setting id="activate_source" value="0"/>#<setting id="activate_source" value="1"/>#' "$f"
done

# Burst 4K movie size cap
B=$U/addon_data/script.elementum.burst/settings.xml
if [ -f "$B" ]; then
    cp -p "$B" "$B.bak-sync-1"
    sed -i -E 's#(<setting id="max_size_movies")[^>]*>[^<]*</setting>#\1>10</setting>#' "$B"
fi

# Live TV groups (by channel name; groups that already exist are left alone)
python3 - <<'PY'
import sqlite3, glob, re, shutil, time
groups = [
 ["פולין", 2, ["TVP1", "TVP2", "TVP Info", "TVP Kultura", "TVP Historia", "TVP ABC", "TVP Sport", "TVP World", "TV Bielsat", "TVP Wilno", "TVP Kobieta", "TVP Dokument", "TVP NAUKA", "TVP Polonia", "TVP Rozrywka", "Historia2", "ALFA TVP", "ABC 2", "Kultura2", "TVP3 Białystok", "TVP3 Bydgoszcz", "TVP3 Gdańsk", "TVP3 Gorzów Wlkp.", "TVP3 Katowice", "TVP3 Kielce", "TVP3 Kraków", "TVP3 Łódź", "TVP3 Lublin", "TVP3 Olsztyn", "TVP3 Opole", "TVP3 Poznań", "TVP3 Rzeszów", "TVP3 Szczecin", "TVP3 Warszawa", "TVP3 Wrocław", "TVP PARLAMENT SEJM", "TVP PARLAMENT SENAT"]],
 ["חדשות", 3, ["TVP Info", "TVP World", "Euronews Polska", "i24NEWS English"]],
 ["ספורט", 4, ["TVP Sport", "Outside TV", "Red Bull TV"]],
 ["מוזיקה", 5, ["Kronehit", "Trace Urban", "Easy Listening", "80's", "Hit List", "90's", "Pop Adult", "Smooth Jazz", "Soul Storm"]],
 ["טבע ורגיעה", 6, ["DroneTV", "Love Nature", "WildEarth", "Adventure Earth", "Naturescape", "The Spa", "ZenLIFE"]],
 ["טיולים ואופנה", 7, ["FashionTV", "Nautical", "INTRAVEL"]],
]
dbs = sorted(glob.glob('/storage/.kodi/userdata/Database/TV*.db'), key=lambda p: int(re.sub(r'\D', '', p.rsplit('/', 1)[1]) or 0))
if not dbs:
    raise SystemExit('no TV db')
db = dbs[-1]
c = sqlite3.connect(db)
r = c.execute("select idGroup from channelgroups where sName='All channels' and bIsRadio=0").fetchone()
if not r:
    raise SystemExit('no All channels group')
byname = {}
for cid, n in c.execute("select m.idChannel, ch.sChannelName from map_channelgroups_channels m join channels ch on ch.idChannel=m.idChannel where m.idGroup=? order by m.iChannelNumber", (r[0],)):
    byname.setdefault(n, cid)
have = {x[0] for x in c.execute("select sName from channelgroups where bIsRadio=0")}
todo = [g for g in groups if g[0] not in have]
print('groups to add:', [g[0] for g in todo])
if todo:
    c.close()
    shutil.copy2(db, db + '.bak-sync-1')
    c = sqlite3.connect(db)
    for name, pos, names in todo:
        cur = c.execute("insert into channelgroups (bIsRadio, iGroupType, sName, iLastWatched, bIsHidden, iPosition, iLastOpened, iClientId, bIsUserSetName, sClientName, iClientPosition) values (0, 2, ?, 0, 0, ?, 0, -1, 1, '', 0)", (name, pos))
        gid = cur.lastrowid
        ids = [byname[n] for n in names if n in byname]
        for i, cid in enumerate(ids, 1):
            c.execute("insert into map_channelgroups_channels (idChannel, idGroup, iChannelNumber, iSubChannelNumber, iOrder, iClientChannelNumber, iClientSubChannelNumber) values (?, ?, ?, 0, ?, 0, 0)", (cid, gid, i, i))
        print(name, len(ids), 'of', len(names), 'channels')
    c.commit()
c.close()
PY

# hang logger
H=/storage/.config/hangwatch.sh
cat > "$H" <<'EOF_HANGWATCH'
#!/bin/sh
L=/storage/hanglog
mkdir -p $L
[ -d $L/current ] && mv $L/current $L/boot-$(date +%Y%m%d-%H%M%S)
ls -d $L/boot-* 2>/dev/null | sort | head -n -5 | xargs rm -rf 2>/dev/null
mkdir -p $L/current; C=$L/current
dmesg > $C/dmesg-boot.log
journalctl -k -f -o short-precise >> $C/dmesg.log 2>&1 &
( while [ ! -f /storage/.kodi/temp/kodi.log ]; do sleep 2; done; tail -F /storage/.kodi/temp/kodi.log ) >> $C/kodi.log 2>&1 &
while true; do
  { echo "=== $(date '+%F %T')"; cat /proc/loadavg; free -m | sed -n 2p; cat /sys/class/thermal/thermal_zone0/temp; top -b -n1 | sed -n 5,12p; } >> $C/stats.log
  [ $(wc -c < $C/stats.log) -gt 20000000 ] && : > $C/stats.log
  sync
  sleep 10
done
EOF_HANGWATCH
chmod 755 "$H"
A=/storage/.config/autostart.sh
[ -f "$A" ] && cp -p "$A" "$A.bak-sync-1" || printf '#!/bin/sh\n' > "$A"
grep -q hangwatch.sh "$A" || echo '(/storage/.config/hangwatch.sh >/dev/null 2>&1 &)' >> "$A"
chmod 755 "$A"

systemctl start kodi
echo done
