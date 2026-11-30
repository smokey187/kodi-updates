#!/bin/sh
# One-time: number Live TV channels in a row again (channels added after renumber-1, e.g. Sweden, were put on top
# and pushed Israel down). Order: Israel by the 'ראשי' group, then the groups of plugin.video.tvgroups/resources/groups.json
# (known order first, then any newer group such as שוודיה), the rest after them.
# Also keeps Kodi from re-sorting/renumbering by the backend (both settings as on the master box).
LOG=/storage/.kodi/temp/smoke-action-renumber-2.log
exec >"$LOG" 2>&1
set -x
G=/storage/.kodi/addons/plugin.video.tvgroups/resources/groups.json
[ -f "$G" ] || { echo "no groups.json yet"; exit 0; }
systemctl stop kodi
sleep 3
S=/storage/.kodi/userdata/guisettings.xml
cp -p "$S" "$S.bak-renumber-2"
for id in pvrmanager.backendchannelorder pvrmanager.usebackendchannelnumbers; do
  sed -i "s#<setting id=\"$id\"[^>]*>true</setting>#<setting id=\"$id\">false</setting>#" "$S"
  grep -q "\"$id\"" "$S" || sed -i "s#</settings>#    <setting id=\"$id\">false</setting>\\n</settings>#" "$S"
done
python3 - "$G" <<'PY'
import sqlite3, json, glob, sys, shutil
g = json.load(open(sys.argv[1], encoding='utf-8'))
db = sorted(glob.glob('/storage/.kodi/userdata/Database/TV*.db'))[-1]
shutil.copy2(db, db + '.bak-renumber-2')
c = sqlite3.connect(db)
allg = c.execute("select idGroup from channelgroups where sName='All channels' and bIsRadio=0").fetchone()[0]
members = c.execute("select m.idChannel, ch.sChannelName from map_channelgroups_channels m join channels ch on ch.idChannel=m.idChannel where m.idGroup=? order by m.iChannelNumber", (allg,)).fetchall()
byname = {}
for cid, n in members:
    byname.setdefault(n, cid)
order = [r[0] for r in c.execute("select m.idChannel from map_channelgroups_channels m join channelgroups gr on gr.idGroup=m.idGroup where gr.sName='ראשי' and gr.bIsRadio=0 order by m.iChannelNumber")]
known = ['פולין', 'חדשות', 'ספורט', 'סרטים', 'ילדים', 'מוזיקה', 'טבע ורגיעה', 'טיולים ואופנה']
for k in known + [k for k in g if k not in known]:
    for n in g.get(k, []):
        cid = byname.get(n)
        if cid and cid not in order:
            order.append(cid)
order += [cid for cid, _ in members if cid not in order]
for i, cid in enumerate(order, 1):
    c.execute("update map_channelgroups_channels set iChannelNumber=?, iOrder=?, iSubChannelNumber=0 where idGroup=? and idChannel=?", (i, i, allg, cid))
c.commit()
print('numbered', len(order), 'in', db)
PY
systemctl start kodi
echo done
