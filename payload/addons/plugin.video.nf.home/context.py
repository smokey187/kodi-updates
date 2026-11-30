# plugin.video.nf.home - context menu: "My List" (add / remove) and "Not interested"
import sys, time
import xbmc, xbmcgui
from lib import RX_MOVIE, RX_SHOW, STATE, load_state, save_json, bump_rev


def identify(li):
    tag = li.getVideoInfoTag()
    mt = tag.getMediaType()
    paths = (li.getPath() or '', xbmc.getInfoLabel('ListItem.FolderPath'), xbmc.getInfoLabel('ListItem.FileNameAndPath'))
    if mt == 'movie':
        k = 'movie'
        tid = tag.getUniqueID('tmdb')
        if not tid:
            for p in paths:
                m = RX_MOVIE.search(p)
                if m:
                    tid = m.group(1)
                    break
    else:
        k = 'tv'
        tid = tag.getUniqueID('tvshow.tmdb') or li.getProperty('tvshow.tmdb')
        if not tid:
            for p in paths:
                m = RX_SHOW.search(p)
                if m:
                    tid = m.group(1)
                    break
        if not tid and mt == 'tvshow':
            tid = tag.getUniqueID('tmdb')
    title = tag.getTitle() if k == 'movie' else (tag.getTVShowTitle() or tag.getTitle())
    return k, (int(tid) if tid and str(tid).isdigit() else None), title, tag


def main(what):
    li = sys.listitem
    k, tid, title, tag = identify(li)
    if not tid:
        xbmcgui.Dialog().notification('My List', 'Could not identify this title', xbmcgui.NOTIFICATION_WARNING, 3000)
        return
    st = load_state()
    key = '%s:%d' % (k, tid)
    if what == 'mylist':
        before = len(st['mylist'])
        st['mylist'] = [m for m in st['mylist'] if '%s:%d' % (m['k'], m['id']) != key]
        if len(st['mylist']) < before:
            msg = 'Removed from My List'
        else:
            art = {a: li.getArt(a) for a in ('poster', 'fanart', 'landscape', 'clearlogo', 'thumb')}
            if k == 'tv':
                for a in ('poster', 'fanart', 'clearlogo'):
                    art[a] = li.getArt('tvshow.' + a) or art[a]
            st['mylist'].append({'k': k, 'id': tid, 'title': title, 'year': str(tag.getYear() or ''),
                                 'plot': '' if k == 'tv' and tag.getMediaType() == 'episode' else tag.getPlot(),
                                 'genres': tag.getGenres(), 'art': {a: v for a, v in art.items() if v}, 'added': time.time()})
            msg = 'Added to My List'
    else:
        if key in st['hidden']:
            st['hidden'].remove(key)
            msg = 'Will be recommended again'
        else:
            st['hidden'].append(key)
            msg = "OK, we won't suggest it again"
    save_json(STATE, st)
    xbmcgui.Dialog().notification(title or 'My List', msg, xbmcgui.NOTIFICATION_INFO, 2500)
    if what == 'hide':
        xbmc.executebuiltin('NotifyAll(plugin.video.nf.home,rebuild)')
    # My List hides while empty: keep empty rows visible for a moment so it can reload and appear
    bump_rev(wait=15 if what == 'mylist' else 0)

