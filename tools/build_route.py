"""日光街道 下見帳：正解線（赤線）と地点の位置を作る。GitHub Actions上で動かす。

1. OpenStreetMap（Overpass API）から、CODH概略線の周り400mの道路・名前付き信号・名前付き地物を取得
2. 底本1の道順どおりの経由点（data/course1_wp.json）を、道路網の最短経路でつなぐ → 道なりの赤線
3. 地点（data/course1_stops.json）の位置を、OSMの名前 → 地理院の住所検索 の順で求める
4. 確認用の地図画像（地理院の標準地図＋赤線＋番号）と報告書を build/ に出力
"""
import json, math, os, sys, time, io, re
import requests, networkx as nx
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'build'); os.makedirs(OUT, exist_ok=True)
UA = {'User-Agent': 'nikko-kaido-shitamicho/1.0 (github.com/Noby33/nikko-kaido)'}
OVERPASS = ['https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']

def log(*a):
    print(*a, flush=True)

def dist(a, b):
    la = math.radians((a[0] + b[0]) / 2)
    return math.hypot((a[1] - b[1]) * 111320 * math.cos(la), (a[0] - b[0]) * 110574)

def overpass(q):
    last = None
    for ep in OVERPASS:
        for k in range(3):
            try:
                r = requests.post(ep, data={'data': q}, headers=UA, timeout=300)
                if r.status_code == 200:
                    return r.json()
                last = f'{ep} HTTP {r.status_code}'
            except Exception as e:
                last = f'{ep} {e}'
            time.sleep(10 * (k + 1))
    raise SystemExit('Overpass failed: ' + str(last))

def gsi_geocode(q):
    try:
        r = requests.get('https://msearch.gsi.go.jp/address-search/AddressSearch', params={'q': q}, headers=UA, timeout=30)
        js = r.json()
        if js:
            g = js[0]['geometry']['coordinates']
            return [g[1], g[0]], js[0]['properties'].get('title', '')
    except Exception as e:
        log('gsi error', q, e)
    return None, ''

def main():
    wp = json.load(open(os.path.join(ROOT, 'data/course1_wp.json')))
    stops = json.load(open(os.path.join(ROOT, 'data/course1_stops.json')))
    html = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    i = html.index('const DATA = ') + 13; j = html.index(';\n', i)
    codh = json.loads(html[i:j])['courses'][0]['line']
    poly = ','.join(f'{p[0]:.5f},{p[1]:.5f}' for p in codh)

    # ---- 1. OSM ----
    hw_ex = 'motorway|motorway_link|construction|proposed|raceway|bus_guideway|corridor|elevator|platform|abandoned'
    q_roads = f'[out:json][timeout:240];way["highway"]["highway"!~"{hw_ex}"]["access"!~"^(no|private)$"](around:450,{poly});out body;>;out skel qt;'
    log('fetch roads'); R = overpass(q_roads)
    names = sorted({w['name'] for w in wp['waypoints'] if w['kind'] in ('sig', 'poi')} | {s['name'].split('（')[0] for s in stops})
    q_named = f'[out:json][timeout:180];(node["highway"="traffic_signals"]["name"](around:700,{poly});node["junction"="yes"]["name"](around:700,{poly});nwr["name"](around:900,{poly})["name"~"{"|".join(re.escape(n) for n in names)}"];way["bridge"]["name"](around:600,{poly}););out center tags;'
    log('fetch named'); N = overpass(q_named)

    nodes = {e['id']: (e['lat'], e['lon']) for e in R['elements'] if e['type'] == 'node'}
    G = nx.Graph(); road_names = {}
    for e in R['elements']:
        if e['type'] == 'way':
            nm = ' '.join(e['tags'].get(k, '') for k in ('name', 'alt_name', 'old_name', 'official_name'))
            if nm.strip():
                for n in e['nodes']:
                    road_names.setdefault(n, set()).add(nm)
    json.dump(sorted({x for v in road_names.values() for x in v}), open(os.path.join(OUT, 'road_names.json'), 'w'), ensure_ascii=False)
    for e in R['elements']:
        if e['type'] != 'way':
            continue
        hw = e['tags'].get('highway', '')
        big = hw in ('trunk', 'trunk_link', 'primary', 'primary_link')
        nd = e['nodes']
        for a, b in zip(nd, nd[1:]):
            if a in nodes and b in nodes:
                d = dist(nodes[a], nodes[b])
                if G.has_edge(a, b) and G[a][b]['len'] <= d:
                    continue
                G.add_edge(a, b, len=d, big=big)
    log('graph', G.number_of_nodes(), 'nodes', G.number_of_edges(), 'edges')
    gnodes = list(G.nodes)
    def nearest(p, maxd=150):
        best, bd = None, 1e9
        for n in gnodes:
            q = nodes[n]
            if abs(q[0] - p[0]) > 0.003 or abs(q[1] - p[1]) > 0.004:
                continue
            d = dist(p, q)
            if d < bd:
                best, bd = n, d
        return (best, bd) if bd <= maxd else (None, bd)

    # named things
    sigs = {}   # name -> list of (lat,lng,node_id)
    pois = {}   # name -> list of (lat,lng)
    bridges = {}
    for e in N['elements']:
        t = e.get('tags', {}); nm = t.get('name');
        if not nm:
            continue
        p = (e['lat'], e['lon']) if e['type'] == 'node' else ((e['center']['lat'], e['center']['lon']) if 'center' in e else None)
        if not p:
            continue
        if e['type'] == 'node' and (t.get('highway') == 'traffic_signals' or t.get('junction') == 'yes'):
            sigs.setdefault(nm, []).append((p[0], p[1], e['id']))
        if e['type'] == 'way' and t.get('bridge'):
            bridges.setdefault(nm, []).append(p)
        pois.setdefault(nm, []).append(p)
    json.dump({k: v for k, v in sigs.items()}, open(os.path.join(OUT, 'osm_signals.json'), 'w'), ensure_ascii=False)

    # ---- 2. 経由点 → 経路 ----
    report = ['# 正解線（赤線）の作成報告', '', f'道路網：{G.number_of_nodes()}ノード', '', '## 経由点', '', '|#|種類|名前|結果|', '|-|-|-|-|']
    prev = tuple(codh[0]); pts = []
    for k, w in enumerate(wp['waypoints']):
        cand = []
        if w['kind'] == 'sig':
            cand = [(c[0], c[1]) for c in sigs.get(w['name'], [])]
        elif w['kind'] == 'bridge':
            cand = bridges.get(w['name'], [])
        elif w['kind'] == 'poi':
            cand = pois.get(w['name'], [])
        elif w['kind'] == 'll':
            cand = [tuple(w['ll'])]
        elif w['kind'] == 'road':
            hits = [nodes[n] for n, v in road_names.items() if n in G and any(m in x and not any(ex in x for ex in w.get('exclude', [])) for x in v for m in w['match'])]
            hits = [h for h in hits if dist(h, w['near']) < 500]
            if hits:
                cand = [min(hits, key=lambda h: dist(h, w['near']))]
        if not cand:
            report.append(f"|{k+1}|{w['kind']}|{w['name']}|{'見つからず（省略）' if w.get('optional') else '**見つからず**'}|")
            continue
        p = min(cand, key=lambda c: dist(c, prev))
        n, d = nearest(p)
        if n is None:
            report.append(f"|{k+1}|{w['kind']}|{w['name']}|道路から{d:.0f}m離れていて使えず|"); continue
        pts.append({'name': w['name'], 'node': n, 'll': nodes[n], 'avoid_trunk': w.get('avoid_trunk', False), 'tf': w.get('trunk_factor', 1.8)})
        report.append(f"|{k+1}|{w['kind']}|{w['name']}|{nodes[n][0]:.6f},{nodes[n][1]:.6f}（候補{len(cand)}）|")
        prev = nodes[n]
    route = []; seglog = []
    for a, b in zip(pts, pts[1:]):
        avoid, tf = a['avoid_trunk'], a['tf']
        wf = (lambda u, v, d: d['len'] * (tf if d['big'] else 1.0)) if avoid else (lambda u, v, d: d['len'])
        try:
            path = nx.shortest_path(G, a['node'], b['node'], weight=wf)
        except nx.NetworkXNoPath:
            seglog.append(f"- {a['name']} → {b['name']}：**道がつながらない**"); continue
        ll = [nodes[x] for x in path]
        L = sum(dist(p, q) for p, q in zip(ll, ll[1:]))
        seglog.append(f"- {a['name']} → {b['name']}：{L:.0f}m（直線{dist(a['ll'], b['ll']):.0f}m、比{L/max(1,dist(a['ll'], b['ll'])):.2f}）")
        route += ll if not route else ll[1:]
    total = sum(dist(p, q) for p, q in zip(route, route[1:]))
    report += ['', f'## 区間（合計 {total/1000:.2f} km）', ''] + seglog
    json.dump({'type': 'Feature', 'properties': {'name': '日本橋→千住 正解線（自動作成・要確認）', 'length_m': round(total)},
               'geometry': {'type': 'LineString', 'coordinates': [[round(p[1], 6), round(p[0], 6)] for p in route]}},
              open(os.path.join(OUT, 'route_c1.geojson'), 'w'), ensure_ascii=False)

    # ---- 3. 地点の位置 ----
    report += ['', '## 地点の位置', '', '|地点|求め方|赤線からの距離|', '|-|-|-|']
    def to_route(p):
        return min(dist(p, q) for q in route[::1]) if route else 9999
    res = []
    for s in stops:
        base = s['name'].split('（')[0].split('・')[0]
        p, how = None, ''
        ga = None
        if '東京都' in s['q']:
            ga, title = gsi_geocode(s['q'][s['q'].index('東京都'):])
            if ga: p, how = tuple(ga), '住所(' + title + ')'
        for key in (s['name'], base):
            if key in pois:
                if ga:  # 住所があれば、その近く(250m以内)のOSMの点で精密化
                    c = min(pois[key], key=lambda c: dist(c, ga))
                    if dist(c, ga) < 250: p, how = c, 'OSM名前＋住所'
                else:
                    p = min(pois[key], key=lambda c: min(dist(c, q) for q in codh)); how = 'OSM名前'
                break
        if not p:
            g, title = gsi_geocode(s['q'])
            if g and min(dist(g, q) for q in codh) < 1500: p, how = tuple(g), '地理院検索(' + title + ')'
        d = to_route(p) if p else None
        res.append({**s, 'll': [round(p[0], 6), round(p[1], 6)] if p else None, 'how': how, 'd': round(d) if d is not None else None})
        report.append(f"|{('%d ' % s['n']) if s.get('n') else ''}{s['name']}|{how or '**未解決**'}|{'' if d is None else str(round(d)) + 'm'}|")
        time.sleep(0.3)
    json.dump(res, open(os.path.join(OUT, 'stops_c1.json'), 'w'), ensure_ascii=False, indent=0)
    open(os.path.join(OUT, 'report_c1.md'), 'w').write('\n'.join(report) + '\n')

    # ---- 4. 確認画像 ----
    render(route, pts, res, codh)
    log('done', total)

def tile_xy(lat, lng, z):
    n = 2 ** z
    x = (lng + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y

_tiles = {}
def tile(z, x, y):
    k = (z, x, y)
    if k not in _tiles:
        try:
            r = requests.get(f'https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png', headers=UA, timeout=30)
            _tiles[k] = Image.open(io.BytesIO(r.content)).convert('RGB')
        except Exception:
            _tiles[k] = Image.new('RGB', (256, 256), (230, 230, 230))
    return _tiles[k]

FONT = None
def font(sz):
    for f in ['/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']:
        if os.path.exists(f):
            return ImageFont.truetype(f, sz)
    return ImageFont.load_default()

def draw_map(fn, lat0, lng0, lat1, lng1, z, route, pts, res, codh):
    x0, y0 = tile_xy(lat1, lng0, z); x1, y1 = tile_xy(lat0, lng1, z)
    tx0, ty0, tx1, ty1 = int(x0), int(y0), int(x1), int(y1)
    W, H = (tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256
    im = Image.new('RGB', (W, H))
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            im.paste(tile(z, tx, ty), ((tx - tx0) * 256, (ty - ty0) * 256))
    def px(p):
        x, y = tile_xy(p[0], p[1], z); return ((x - tx0) * 256, (y - ty0) * 256)
    d = ImageDraw.Draw(im, 'RGBA')
    c = [px(p) for p in codh]
    for a, b in zip(c, c[1:]):
        d.line([a, b], fill=(0, 120, 255, 150), width=3)
    r = [px(p) for p in route]
    if len(r) > 1:
        d.line(r, fill=(255, 255, 255, 230), width=11, joint='curve'); d.line(r, fill=(210, 0, 0, 255), width=6, joint='curve')
    f1, f2 = font(15 if z >= 16 else 12), font(13 if z >= 16 else 11)
    for w in pts:
        x, y = px(w['ll']); d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=(29, 79, 158), outline='white', width=2)
        d.text((x + 9, y - 22), w['name'], font=f2, fill=(29, 79, 158), stroke_width=3, stroke_fill='white')
    for s in res:
        if not s['ll'] or not s.get('n'):
            continue
        x, y = px(s['ll']); d.ellipse([x - 11, y - 11, x + 11, y + 11], fill=(230, 120, 0), outline='white', width=2)
        d.text((x, y), str(s['n']), font=f1, fill='white', anchor='mm')
    # crop to bbox
    a, b = px((lat1, lng0)), px((lat0, lng1))
    im = im.crop((int(a[0]), int(a[1]), int(b[0]), int(b[1])))
    im.save(os.path.join(OUT, fn), optimize=False)

def render(route, pts, res, codh):
    for f in os.listdir(OUT):
        if f.startswith('seg') and f.endswith('.png'):
            os.remove(os.path.join(OUT, f))
    allp = route + [tuple(p) for p in codh]
    la = [p[0] for p in allp]; lo = [p[1] for p in allp]
    draw_map('overview_c1.png', min(la) - .002, min(lo) - .003, max(la) + .002, max(lo) + .003, 14, route, pts, res, codh)
    # 約1.2kmごとの拡大図
    seg, acc, k = [route[0]], 0, 1
    for p, q in zip(route, route[1:]):
        acc += dist(p, q); seg.append(q)
        if acc > 1200 or q is route[-1]:
            la = [x[0] for x in seg]; lo = [x[1] for x in seg]
            draw_map(f'seg{k:02d}_c1.png', min(la) - .0018, min(lo) - .0022, max(la) + .0018, max(lo) + .0022, 17, route, pts, res, codh)
            seg, acc, k = [q], 0, k + 1

if __name__ == '__main__':
    main()
