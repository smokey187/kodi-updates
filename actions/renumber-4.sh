#!/bin/sh
# One-time: reinstall the auto-renumber hook with correct Hebrew group names (renumber-3 had them garbled,
# so Polish channels got 1.. instead of Israel). Original purpose: install the auto-renumber hook (Kodi gives newly added Live TV channels numbers from 1,
# which clash with Israel 1-33). After this, every Kodi start puts the channels back in order.
LOG=/storage/.kodi/temp/smoke-action-renumber-4.log
exec >"$LOG" 2>&1
set -x
F=/storage/.config/smoke-renumber.sh
cat > "$F" <<'EOF_SMOKE_RENUMBER'
#!/bin/sh
# Keeps Live TV channel numbers in order: Israel ('ראשי' group) 1..N, then the groups of
# plugin.video.tvgroups groups.json (known order first, newer groups such as שוודיה after), then the rest.
# Kodi gives newly added channels low numbers (duplicates with Israel); this puts them back in order.
#   smoke-renumber.sh        run by kodi.service ExecStartPre (Kodi is stopped): fix if needed
#   smoke-renumber.sh check  report only, changes nothing
MODE=${1:-fix}
LOG=/storage/.kodi/temp/smoke-renumber.log
G=/storage/.kodi/addons/plugin.video.tvgroups/resources/groups.json
[ -f "$G" ] || exit 0
ls /storage/.kodi/userdata/Database/TV*.db >/dev/null 2>&1 || exit 0

renum() { # $1 = check|fix ; check exits 1 when numbering is out of order
python3 - "$G" "$1" <<'PY'
import sqlite3, json, glob, sys, shutil, time, re
g = json.load(open(sys.argv[1], encoding='utf-8'))
db = sorted(glob.glob('/storage/.kodi/userdata/Database/TV*.db'), key=lambda p: int(re.sub(r'\D', '', p.rsplit('/', 1)[1]) or 0))[-1]
c = sqlite3.connect(db)
r = c.execute("select idGroup from channelgroups where sName='All channels' and bIsRadio=0").fetchone()
if not r: sys.exit(0)
allg = r[0]
members = c.execute("select m.idChannel, ch.sChannelName, m.iChannelNumber from map_channelgroups_channels m join channels ch on ch.idChannel=m.idChannel where m.idGroup=? order by m.iChannelNumber, m.idChannel", (allg,)).fetchall()
byname = {}
for cid, n, _ in members:
    byname.setdefault(n, cid)
ids = {cid for cid, _, _ in members}
order = [x[0] for x in c.execute("select m.idChannel from map_channelgroups_channels m join channelgroups gr on gr.idGroup=m.idGroup where gr.sName='ראשי' and gr.bIsRadio=0 order by m.iChannelNumber", ) if x[0] in ids]
known = ['פולין', 'חדשות', 'ספורט', 'סרטים', 'ילדים', 'מוזיקה', 'טבע ורגיעה', 'טיולים ואופנה']
for k in known + [k for k in g if k not in known]:
    for n in g.get(k, []):
        cid = byname.get(n)
        if cid and cid not in order:
            order.append(cid)
order += [cid for cid, _, _ in members if cid not in order]
cur = {cid: num for cid, _, num in members}
bad = [cid for i, cid in enumerate(order, 1) if cur[cid] != i]
if sys.argv[2] == 'check':
    print(time.strftime('%F %T'), 'check:', len(bad), 'of', len(order), 'out of place')
    sys.exit(1 if bad else 0)
if not bad:
    print(time.strftime('%F %T'), 'ok,', len(order), 'channels in order')
    sys.exit(0)
c.close()
shutil.copy2(db, db + '.bak-renumber-' + time.strftime('%Y%m%d-%H%M'))
c = sqlite3.connect(db)
for i, cid in enumerate(order, 1):
    c.execute("update map_channelgroups_channels set iChannelNumber=?, iOrder=?, iSubChannelNumber=0 where idGroup=? and idChannel=?", (i, i, allg, cid))
c.commit()
print(time.strftime('%F %T'), 'renumbered', len(bad), 'of', len(order), 'in', db)
PY
}

exec >>"$LOG" 2>&1
renum "$MODE"
# keep the log small
tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
EOF_SMOKE_RENUMBER
chmod 755 "$F"
D=/storage/.config/system.d/kodi.service.d
mkdir -p "$D"
printf '[Service]\n# renumber Live TV channels before Kodi opens the DB (smoke-renumber.sh)\nExecStartPre=-/storage/.config/smoke-renumber.sh\n' > "$D/smoke-renumber.conf"
systemctl daemon-reload
systemctl restart kodi
echo done
