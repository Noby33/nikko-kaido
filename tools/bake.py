"""build/ の正解線・地点の位置を index.html のデータに組み込む（手元で実行）。"""
import json, math, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def dist(a, b):
    la = math.radians((a[0] + b[0]) / 2)
    return math.hypot((a[1] - b[1]) * 111320 * math.cos(la), (a[0] - b[0]) * 110574)

def simplify(pts, tol):
    """Douglas-Peucker（許容誤差 tol m）。曲がり角は残し、直線区間だけ間引く"""
    if len(pts) < 3:
        return pts
    def perp(p, a, b):
        la = math.radians(p[0]); kx, ky = 111320 * math.cos(la), 110574
        ax, ay, bx, by = (a[1] - p[1]) * kx, (a[0] - p[0]) * ky, (b[1] - p[1]) * kx, (b[0] - p[0]) * ky
        dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy
        t = max(0, min(1, -(ax * dx + ay * dy) / L2)) if L2 else 0
        return math.hypot(ax + t * dx, ay + t * dy)
    keep = [False] * len(pts); keep[0] = keep[-1] = True; st = [(0, len(pts) - 1)]
    while st:
        i, j = st.pop(); md, mi = 0, -1
        for k in range(i + 1, j):
            d = perp(pts[k], pts[i], pts[j])
            if d > md: md, mi = d, k
        if md > tol:
            keep[mi] = True; st += [(i, mi), (mi, j)]
    return [p for p, k in zip(pts, keep) if k]

def main():
    p = os.path.join(ROOT, 'index.html'); t = open(p, encoding='utf-8').read()
    i = t.index('const DATA = ') + 13; j = t.index(';\n', i); D = json.loads(t[i:j])
    c = D['courses'][0]
    g = json.load(open(os.path.join(ROOT, 'build/route_c1.geojson')))
    route = [[round(q[1], 6), round(q[0], 6)] for q in g['geometry']['coordinates']]
    red = simplify(route, 1.0)
    c['red'] = [red]
    st = {s['key']: s for s in json.load(open(os.path.join(ROOT, 'build/stops_c1.json')))}
    sigs = json.load(open(os.path.join(ROOT, 'build/osm_signals.json')))
    n_set = 0
    for s in c['stops']:
        key = ('p' + str(s['n'])) if s.get('n') else (s.get('id') or ((s.get('k') or '') + ':' + s['name']))
        r = st.get(key)
        for f in ('lat', 'lng', 'loc'):
            if s.get('k') != 'post': s.pop(f, None)
        if r and r.get('ll') and not r['how'].startswith('地理院検索') and not (r.get('d') or 0) > 600:
            s['lat'], s['lng'] = r['ll']; s['loc'] = r['how']; n_set += 1
        elif s.get('k') == 'sig':
            nm = s['name'].split('（')[0]
            if nm in sigs:
                best = min(sigs[nm], key=lambda q: min(dist(q, r2) for r2 in red))
                s['lat'], s['lng'] = round(best[0], 6), round(best[1], 6); s['loc'] = 'OSM信号'; n_set += 1
    t = t[:i] + json.dumps(D, ensure_ascii=False, separators=(',', ':')) + t[j:]
    open(p, 'w', encoding='utf-8').write(t)
    L = sum(dist(a, b) for a, b in zip(route, route[1:]))
    print('red points', len(route), '->', len(red), 'length', round(L), 'stops located', n_set)

if __name__ == '__main__':
    main()
