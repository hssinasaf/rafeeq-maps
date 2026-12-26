#!/usr/bin/env python3
"""Builds an offline map pack (.rfj) for the app from an OpenStreetMap extract.

  pip install osmium shapely
  python build_map.py iraq-latest.osm.pbf out/ --regions regions.json [--overture places.geojson] [--extra my_places.csv]

One pack holds: vector drawing tiles, a routing graph with turn restrictions, and a place index.
Map data (c) OpenStreetMap contributors, ODbL. Keep that credit visible in the app.
"""
import argparse, csv, gzip, json, math, os, re, struct, sys, time
from array import array
from collections import defaultdict
import osmium
from shapely import wkb as swkb
from shapely.geometry import box, Point
from shapely.validation import make_valid

CLASSES = ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential',
           'living_street', 'service', 'track', 'pedestrian', 'footway']
CID = {c: i for i, c in enumerate(CLASSES)}
CID.update({'motorway_link': 0, 'trunk_link': 1, 'primary_link': 2, 'secondary_link': 3, 'tertiary_link': 4,
            'road': 5, 'path': 11, 'steps': 11, 'cycleway': 11})
SPEED = [100, 80, 60, 50, 40, 40, 25, 15, 12, 15]
DRIVABLE = 9          # highest routable class id
CATS = ['fuel', 'charging', 'mosque', 'worship', 'restaurant', 'cafe', 'hospital', 'clinic', 'pharmacy', 'police',
        'school', 'university', 'bank', 'atm', 'market', 'shop', 'repair', 'wash', 'tyres', 'hotel', 'parking',
        'gov', 'park', 'landmark', 'place', 'city', 'town', 'suburb', 'village', 'street',
        'mall']      # append only: the app stores these numbers
CATID = {c: i for i, c in enumerate(CATS)}
AMENITY = {'fuel': 'fuel', 'charging_station': 'charging', 'restaurant': 'restaurant', 'fast_food': 'restaurant', 'food_court': 'restaurant',
           'cafe': 'cafe', 'ice_cream': 'cafe', 'hospital': 'hospital', 'clinic': 'clinic', 'doctors': 'clinic',
           'dentist': 'clinic', 'pharmacy': 'pharmacy', 'police': 'police', 'school': 'school', 'kindergarten': 'school',
           'university': 'university', 'college': 'university', 'bank': 'bank', 'bureau_de_change': 'bank', 'atm': 'atm',
           'marketplace': 'market', 'car_wash': 'wash', 'parking': 'parking', 'townhall': 'gov', 'courthouse': 'gov',
           'post_office': 'gov', 'embassy': 'gov', 'fire_station': 'gov', 'cinema': 'landmark', 'theatre': 'landmark'}
PLACE = {'city': 'city', 'town': 'town', 'suburb': 'suburb', 'neighbourhood': 'suburb', 'quarter': 'suburb',
         'village': 'village', 'hamlet': 'village'}
# First match wins. Matched on whole words of the Overture category ("park" must not match "parking", nor "atm" "treatment")
OVERTURE = [(re.compile(r'(?:^|_)(?:' + k + r')(?:_|$)'), v) for k, v in [
    ('gas_station|fuel|petrol', 'fuel'), ('charging', 'charging'), ('mosque', 'mosque'),
    ('car_wash|car_detailing|auto_detailing', 'wash'), ('tires?|tire_shop|tire_dealer', 'tyres'), ('parking', 'parking'),
    ('car_dealer|auto_dealer|automotive_dealer|motorcycle_dealer|car_rental|auto_insurance|auto_company', 'shop'),
    ('auto|automotive|mechanic|car_repair|towing|transmission|car_stereo|windshield', 'repair'),
    ('shopping_mall|shopping_center|shopping_centre|mall', 'mall'),
    ('restaurant|fast_food|food_court|diner|steakhouse|buffet', 'restaurant'), ('coffee|cafe|tea_room|ice_cream', 'cafe'),
    ('hotel|motel|hostel|resort|inn|lodging|bed_and_breakfast', 'hotel'), ('hospital', 'hospital'),
    ('clinic|doctor|dentist|medical_center', 'clinic'), ('pharmacy', 'pharmacy'), ('police', 'police'),
    ('university|college', 'university'), ('school|preschool|kindergarten', 'school'), ('atms?', 'atm'), ('bank|credit_union|banks', 'bank'),
    ('supermarket|grocery|market|convenience_store|department_store', 'market'), ('government', 'gov'),
    ('park|garden|playground|zoo|amusement_park|water_park', 'park'), ('store|shop|shopping|salon|bakery|boutique', 'shop'),
    ('landmark|museum|monument|stadium|cinema|movie_theater', 'landmark')]]
def rx(s): return re.compile(s, re.I)


# Community data has plenty of wrong tags (a haulage office filed as a pharmacy). The name decides when it is clear.
MALL = rx(r'(?:^|\s)(?:ال)?مول(?:\s|$)|\bmall\b')
CENTRE = rx(MALL.pattern + r'|مجمع.*تجاري|المجمع التجاري|سيتي سنتر|city cent|shopping|avenue|[أا]فنيو|plaza|بلازا|galleria|مۆڵ|avm\b')
HOTEL = rx(r'فندق|فنادق|شقق|موتيل|سياحي|[أا]وتيل|هوتيل|نزل|hotel|\botel|motel|hostel|suite|apart|resort|\binn\b|guest|hilton|marriott|ramada|rotana|sheraton|radisson|millennium|هۆتێل|هوتێل|هۆتێڵ|ئوتێل|مۆتێل|میوان|konağı')
PHARM = rx(r'صيدل|صیدل|صدلي|^ص\s*[.\s]|pharmac|parmacy|eczane|دەرمانخان|دةرمانخان|درمانخان|داروخان|فارما|فارمس')
HOSP = rx(r'مستشف|مشفى|مشفي|hosp|hastane|نەخۆشخان|نه‌خۆشخان|نةخوشخان|بیمارستان|مدينة الطب|medical city')
EMERG = rx(r'طوار[ئي]|[إا]سعاف|emergency')
MED = rx(r'عياد|طبي|طبيب|دكتور|دکتۆر|پزیشک|بزيشك|صحي|صحة|مستوصف|مختبر|جراح|[أا]سنان|عيون|شعاع|تاقیگ|clinic|clinik|medic|health|doctor|dent|\bdr\b|^د\s*[.\s]|klini|tıp|sağlık|نۆرینگ|نۆڕینگ|nor[ei]ngay|laborator|\blab\b|تةلاري|کلینیک')
PARK = rx(r'پاڕک|متنزه|منتزه|متنزة|حديق|حدائق|بارك|پارک|پارك|park|باخ|بوستان|garden|bahçe|مدينة [أا]لعاب|zoo|حيوان|غاب')
FUEL = rx(r'محط|وقود|بنزين|بانزين|بەنزین|بنزین|بةنزين|petrol|station|fuel|\bgas|سوخت|سووتەمەن|سوتەمەن|وێستگ|نفط|الدريس|shell|oil|akaryakıt|غاز|کاز')
NOT_SHOP = rx(r'نقليات|شركة|شارع|موكب|جسر|تقاطع|ساحة|فلكة|مدرسة|جامع |حسيني|دائرة')
SPORT = rx(r'ملعب|ملاعب|stadium|یاریگ|sport|رياض')
BAKERY = rx(r'^(?:مخبز|مخابز|[أا]فران|فرن|صمون)')


def refine(c, name, osm=True):
    """Checks the kind against the name. osm=False: machine-collected places, which must prove the important kinds."""
    if not name: return c
    if c in ('hospital', 'clinic', 'pharmacy', 'place') and re.search(r'بيطر|بيطار|\bvet', name, re.I): return 'place'
    if c in ('market', 'shop') and MALL.search(name): return 'mall'
    if c == 'mall' and not osm and not CENTRE.search(name): return 'shop'
    if c in ('clinic', 'hospital', 'shop', 'place', 'market', 'pharmacy') and PHARM.search(name): return 'pharmacy'
    if c in ('clinic', 'hospital', 'place') and HOSP.search(name): return 'hospital'
    if c in ('hospital', 'pharmacy'):
        if c == 'hospital' and EMERG.search(name): return c
        if MED.search(name) and not re.search('مستلزمات', name): return 'clinic'
        bad = c == 'pharmacy' and re.search('مذخر|مستلزمات|تجهيز|سيارة|مصبغ|عطار|قاعة|مكتب|مجمع', name)
        return 'place' if not osm or bad or NOT_SHOP.search(name) else c
    if c == 'hotel': return c if HOTEL.search(name) or (osm and not re.match('بيت |دار|عمارة|شارع|موكب|مضيف|مجمع|مطعم|استاذ|مهندس|مدخل|ركن', name)) else 'restaurant' if re.match('مطعم', name) else 'place'
    if c == 'park':
        if PARK.search(name): return c
        return 'landmark' if SPORT.search(name) else c if osm and not NOT_SHOP.search(name) else 'place'
    if c == 'fuel': return c if osm or FUEL.search(name) else 'place'
    if c == 'restaurant' and BAKERY.match(name): return 'shop'
    if c in ('shop', 'place') and re.match('مطعم ', name): return 'restaurant'
    if c == 'repair' and re.match('معرض|معارض', name): return 'shop'
    return c


def nm(t):
    return (t.get('name:ar') or t.get('name') or t.get('name:en') or '').strip()


def poi_cat(t):
    c = base_cat(t)
    return refine(c, nm(t)) if c else None


def base_cat(t):
    if 'place' in t and t['place'] in PLACE: return PLACE[t['place']]
    a = t.get('amenity')
    if a == 'place_of_worship':
        # Never guess a mosque: many untagged places are churches, monasteries or temples
        known = t.get('religion') == 'muslim' or t.get('building') == 'mosque'
        named = 'religion' not in t and re.search(r'جامع|مسجد|حسيني|مصلى|mosque|masjid|mizgeft|مزگەوت', nm(t), re.I)
        return 'mosque' if known or named else 'worship'
    if a in AMENITY: return AMENITY[a]
    s = t.get('shop')
    if s in ('car_repair', 'car_parts') or t.get('craft') in ('car_repair', 'auto_electrician') or a == 'vehicle_inspection': return 'repair'
    if s == 'mall': return 'mall'
    if s == 'tyres': return 'tyres'
    if s in ('supermarket', 'department_store', 'wholesale'): return 'market'
    if s and s not in ('no', 'vacant'): return 'shop'
    if t.get('tourism') in ('hotel', 'motel', 'hostel', 'resort'): return 'hotel'
    # In Iraq these two tags are often put on private houses, so the name must say it is a lodging
    if t.get('tourism') in ('guest_house', 'apartment', 'chalet'): return 'hotel' if HOTEL.search(nm(t)) else 'place'
    if t.get('tourism') in ('theme_park', 'zoo') or t.get('leisure') in ('water_park', 'amusement_arcade'): return 'park'
    if t.get('tourism') in ('attraction', 'museum', 'viewpoint') or 'historic' in t: return 'landmark'
    if t.get('office') == 'government': return 'gov'
    if t.get('leisure') in ('park', 'garden', 'playground', 'nature_reserve'): return 'park'
    if t.get('leisure') in ('stadium', 'sports_centre'): return 'landmark'
    if t.get('man_made') in ('tower',) or t.get('bridge:name'): return 'landmark'
    if 'office' in t or 'craft' in t or 'amenity' in t: return 'place'
    return None


def maxspeed(v):
    m = re.match(r'(\d+)\s*(mph)?$', v or '')
    if not m: return 0
    s = int(m.group(1)) * (1.609 if m.group(2) else 1)
    return int(s) if 5 <= s <= 200 else 0


class Reader(osmium.SimpleHandler):
    def __init__(self, bb):
        super().__init__()
        self.bb = bb
        self.roads, self.lines, self.polys, self.pois, self.restr = [], [], [], [], []
        self.fab = osmium.geom.WKBFactory()

    def inside(self, lon, lat):
        b = self.bb
        return b[0] <= lon <= b[2] and b[1] <= lat <= b[3]

    def node(self, n):
        if not len(n.tags) or not n.location.valid() or not self.inside(n.location.lon, n.location.lat): return
        t = dict(n.tags); c = poi_cat(t); name = nm(t)
        if c and (name or c in ('fuel', 'charging', 'mosque', 'atm', 'parking')):
            self.pois.append((n.location.lat, n.location.lon, c, name))

    def way(self, w):
        t = w.tags
        h = t.get('highway'); river = t.get('waterway') in ('river', 'canal', 'stream', 'drain'); rail = t.get('railway') == 'rail'
        if not (h in CID or river or rail): return
        pts = [(n.ref, n.location.lat, n.location.lon) for n in w.nodes if n.location.valid()]
        if len(pts) < 2 or not any(self.inside(p[2], p[1]) for p in pts): return
        if h not in CID:
            self.lines.append(('r' if river else 't', nm(dict(t)), [(p[2], p[1]) for p in pts])); return
        if t.get('area') == 'yes': return
        c = CID[h]
        acc = t.get('motor_vehicle') or t.get('vehicle') or t.get('access') or 'yes'
        drive = c <= DRIVABLE and acc not in ('no', 'private', 'agricultural', 'forestry', 'military')
        rb = t.get('junction') in ('roundabout', 'circular')
        o = t.get('oneway')
        ow = -1 if o == '-1' else 1 if o in ('yes', '1', 'true') or (o is None and (rb or h == 'motorway')) else 0
        self.roads.append((w.id, c, h.endswith('_link'), rb, ow, maxspeed(t.get('maxspeed')), drive,
                           nm(dict(t)) or t.get('ref', ''), pts))

    def area(self, a):
        t = dict(a.tags); k = None
        if t.get('natural') == 'water' or t.get('waterway') == 'riverbank' or t.get('landuse') in ('reservoir', 'basin'): k = 'w'
        elif t.get('leisure') in ('park', 'garden', 'pitch', 'golf_course') or t.get('landuse') in ('grass', 'forest', 'orchard', 'farmland', 'recreation_ground', 'cemetery') or t.get('natural') == 'wood': k = 'g'
        elif t.get('building', 'no') != 'no': k = 'b'
        c = poi_cat(t); name = nm(t)
        if not k and not c: return
        try: g = swkb.loads(self.fab.create_multipolygon(a), hex=True)
        except Exception: return
        p = g.representative_point() if c else g.centroid
        if c and self.inside(p.x, p.y) and (name or c in ('fuel', 'charging', 'mosque', 'parking')):
            self.pois.append((p.y, p.x, c, name))
        if k and g.intersects(box(*self.bb)): self.polys.append((k, g))

    def relation(self, r):
        v = r.tags.get('restriction')
        if r.tags.get('type') != 'restriction' or not v: return
        f = to = via = None
        for m in r.members:
            if m.role == 'from' and m.type == 'w': f = m.ref
            elif m.role == 'to' and m.type == 'w': to = m.ref
            elif m.role == 'via' and m.type == 'n': via = m.ref
        if f and to and via: self.restr.append((v.startswith('only'), f, via, to))


def dist(a, b):
    p = math.pi / 180
    h = math.sin((b[0] - a[0]) * p / 2) ** 2 + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2
    return 12742000 * math.asin(min(1, math.sqrt(h)))


class Names:
    def __init__(self): self.ix = {'': 0}; self.l = ['']
    def __call__(self, s):
        if s not in self.ix: self.ix[s] = len(self.l); self.l.append(s)
        return self.ix[s]


def merc(lon, lat, z):
    n = 1 << z
    lat = max(-85, min(85, lat))
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(lat * math.pi / 180)) / math.pi) / 2 * n


def be(a):
    if sys.byteorder == 'little': a = array(a.typecode, a); a.byteswap()
    return a.tobytes()


# ---------- routing graph ----------
def graph(roads, restr, names, bb):
    use = defaultdict(int)
    for r in roads:
        if not r[6]: continue
        p = r[8]
        for i, x in enumerate(p): use[x[0]] += 2 if i in (0, len(p) - 1) else 1
    # Vias of restrictions must stay junctions
    for x in restr: use[x[2]] += 2
    nid, nodes, segs = {}, [], []
    def node(x):
        if x[0] not in nid: nid[x[0]] = len(nodes); nodes.append((x[1], x[2]))
        return nid[x[0]]
    for r in roads:
        if not r[6]: continue
        cur = [r[8][0]]
        for x in r[8][1:]:
            cur.append(x)
            if use[x[0]] >= 2:
                if any(bb[0] <= q[2] <= bb[2] and bb[1] <= q[1] <= bb[3] for q in cur):
                    segs.append((node(cur[0]), node(cur[-1]), r, cur))
                cur = [x]
    geom, edges, grid = bytearray(), [], defaultdict(set)
    for a, b, r, pts in segs:
        L = sum(dist(pts[i][1:], pts[i + 1][1:]) for i in range(len(pts) - 1))
        ptr = len(geom)
        q = [(round(p[1] * 1e6), round(p[2] * 1e6)) for p in pts]
        d = []
        for i in range(1, len(q)):
            k = max(1, math.ceil(max(abs(q[i][0] - q[i - 1][0]), abs(q[i][1] - q[i - 1][1])) / 32000))
            prev = q[i - 1]
            for j in range(1, k + 1):
                c = (round(q[i - 1][0] + (q[i][0] - q[i - 1][0]) * j / k), round(q[i - 1][1] + (q[i][1] - q[i - 1][1]) * j / k))
                d.append((c[0] - prev[0], c[1] - prev[1])); prev = c
        parts = [d]
        geom += struct.pack('>iii', q[0][0], q[0][1], len(d)) + b''.join(struct.pack('>hh', *x) for x in parts[0])
        c, link, rb, ow, ms = r[1], r[2], r[3], r[4], r[5]
        v = min(ms or SPEED[c], 110) * (0.9 if ms else 1) * (0.6 if link and not ms else 1)
        t = max(1, round(L / (v / 3.6) * 10)); base = c | (64 if rb else 0) | (128 if link else 0) | (ms << 8)
        ni = names(r[7]); Ld = max(1, round(L * 10)); e = []
        if ow >= 0: e.append((a, b, Ld, t, ni, ptr, base, r[0]))
        if ow <= 0: e.append((b, a, Ld, t, ni, ptr, base | 32, r[0]))
        edges += e
        lead = len(edges) - len(e)
        x, y = q[0]; cells = {(x // 5000, y // 5000)}
        for dx, dy in d:
            n = max(1, max(abs(dx), abs(dy)) // 2500 + 1)
            for j in range(1, n + 1): cells.add(((x + dx * j // n) // 5000, (y + dy * j // n) // 5000))
            x += dx; y += dy
        for cc in cells: grid[cc].add(lead)
    order = sorted(range(len(edges)), key=lambda i: edges[i][0])
    pos = [0] * len(edges)
    for i, o in enumerate(order): pos[o] = i
    E = [edges[o] for o in order]
    first = [0] * (len(nodes) + 1)
    for e in E: first[e[0] + 1] += 1
    for i in range(len(nodes)): first[i + 1] += first[i]
    into = defaultdict(list)
    for i, e in enumerate(E): into[e[1]].append(i)
    bans = set()
    for only, f, via, to in restr:
        n = nid.get(via)
        if n is None: continue
        fr = [i for i in into[n] if E[i][7] == f]; out = range(first[n], first[n + 1])
        good = [i for i in out if E[i][7] == to]
        if not fr or not good: continue
        for a in fr:
            for b in out:
                if (b in good) != only and not (only and E[b][5] == E[a][5]): bans.add((a, b))
    keys = sorted(grid); goff, glist = [0], []
    for k in keys: glist += sorted(pos[i] for i in grid[k]); goff.append(len(glist))
    gk = [(k[0] + 20000) * 100000 + (k[1] + 40000) for k in keys]
    s = {}
    s['nodes'] = be(array('i', [round(v * 1e6) for n in nodes for v in n]))
    s['first'] = be(array('i', first))
    s['edges'] = be(array('i', [v for e in E for v in (e[0], e[1], e[2], e[3], e[4], e[5], e[6])]))
    s['geom'] = bytes(geom)
    s['gkeys'] = b''.join(struct.pack('>q', k) for k in gk)
    s['goff'] = be(array('i', goff)); s['glist'] = be(array('i', glist))
    s['bans'] = b''.join(struct.pack('>ii', *b) for b in sorted(bans))
    return s, dict(nodes=len(nodes), edges=len(E), cells=len(keys), bans=len(bans))


# ---------- drawing tiles ----------
LAYERS = {0: 7, 1: 11, 2: 14, 3: 14}


def tiles(rd, pois, bb):
    T = defaultdict(lambda: defaultdict(list))
    def key(l, x, y): return l << 28 | x << 14 | y
    def line(l, kind, c, name, ll):
        z = LAYERS[l]; pts = [merc(x, y, z) for x, y in ll]
        if l < 2:   # drop points that are invisible at this zoom
            tol = 1 / 1024; k = [pts[0]]
            for p in pts[1:-1]:
                if abs(p[0] - k[-1][0]) + abs(p[1] - k[-1][1]) > tol: k.append(p)
            pts = k + [pts[-1]]
        run = {}
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            for tx in range(int(min(a[0], b[0]) - .02), int(max(a[0], b[0]) + .02) + 1):
                for ty in range(int(min(a[1], b[1]) - .02), int(max(a[1], b[1]) + .02) + 1):
                    k = (tx, ty)
                    if k in run and run[k][-1][-1] == i: run[k][-1][-1] = i + 1
                    else: run.setdefault(k, []).append([i, i + 1])
        for (tx, ty), rs in run.items():
            for i, j in rs: T[key(l, tx, ty)][kind].append([c, name, delta(pts[i:j + 1], tx, ty)])
    def delta(pts, tx, ty):
        o = []; px = py = 0
        for i, p in enumerate(pts):
            x = max(-30000, min(30000, round((p[0] - tx) * 4096))); y = max(-30000, min(30000, round((p[1] - ty) * 4096)))
            if i and x == px and y == py: continue
            o += [x - px, y - py]; px, py = x, y
        return o
    def poly(l, kind, g):
        z = LAYERS[l]; n = 1 << z; b = g.bounds
        x0, y1 = merc(b[0], b[1], z); x1, y0 = merc(b[2], b[3], z)
        if (x1 - x0) * (y1 - y0) < (2e-6 if l < 2 else 0): return
        tol = 360 / n / (512 if l < 2 else 2048); s = g.simplify(tol) if kind != 'b' else g
        if not s.is_valid: s = make_valid(s)
        many = int(x1) > int(x0) or int(y1) > int(y0)
        for tx in range(int(x0), int(x1) + 1):
            for ty in range(int(y0), int(y1) + 1):
                q = s
                if many:
                    m = .02
                    lat = lambda v: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * v / n))))
                    q = s.intersection(box((tx - m) / n * 360 - 180, lat(ty + 1 + m), (tx + 1 + m) / n * 360 - 180, lat(ty - m)))
                for p in getattr(q, 'geoms', [q]):
                    if p.geom_type != 'Polygon' or p.is_empty: continue
                    rings = [delta([merc(x, y, z) for x, y in r.coords], tx, ty) for r in [p.exterior] + list(p.interiors)]
                    T[key(3 if kind == 'b' else l, tx, ty)][kind].append(rings)
    for r in rd.roads:
        ll = [(p[2], p[1]) for p in r[8]]; c = r[1]
        line(2, 'r', c + (16 if r[2] else 0) + (32 if r[4] else 0), r[7], ll if r[4] >= 0 else ll[::-1])
        if c <= 4: line(1, 'r', c, r[7] if c <= 2 else '', ll)
        if c <= 2: line(0, 'r', c, '', ll)
    for k, name, ll in rd.lines:
        line(2, 'l', 0 if k == 'r' else 1, name, ll)
        if name or k == 't': line(1, 'l', 0 if k == 'r' else 1, '', ll)
    for k, g in rd.polys:
        if k == 'b': poly(2, k, g)
        else:
            poly(2, k, g); poly(1, k, g)
            if k == 'w' and g.area > 1e-5: poly(0, k, g)
    for lat, lon, c, name in pois:
        if c == 'street' or not (bb[0] <= lon <= bb[2] and bb[1] <= lat <= bb[3]): continue
        for l in ([0, 1, 2] if c == 'city' else [1, 2] if c in ('town', 'suburb', 'village') else [2]):
            x, y = merc(lon, lat, LAYERS[l])
            T[key(l, int(x), int(y))]['p'].append([CATID[c], name, int((x % 1) * 4096), int((y % 1) * 4096)])
    keys = sorted(T); blob = bytearray(); ix = array('i')
    for k in keys:
        z = gzip.compress(json.dumps(T[k], ensure_ascii=False, separators=(',', ':')).encode(), 9, mtime=0)
        ix.extend([k, len(blob), len(z)]); blob += z
    return {'tix': be(ix), 'tiles': bytes(blob)}, len(keys)


def extra_pois(args, bb):
    out = []
    if args.overture:
        d = json.load(open(args.overture, encoding='utf-8'))
        for f in d.get('features', []):
            p = f.get('properties') or {}; g = (f.get('geometry') or {}).get('coordinates')
            n = p.get('names') or {}
            name = ((n.get('common') or {}).get('ar') if isinstance(n.get('common'), dict) else None) or n.get('primary')
            if not name or not g or (p.get('confidence') or 1) < .6 or p.get('operating_status') in ('permanently_closed',): continue
            cat = str((p.get('categories') or {}).get('primary') or p.get('basic_category') or '')
            c = refine(next((v for k, v in OVERTURE if k.search(cat)), 'place'), name, osm=False)
            out.append((g[1], g[0], c, name.strip()))
    if args.extra:
        for r in csv.DictReader(open(args.extra, encoding='utf-8-sig')):
            if r['type'] not in CATID: sys.exit('Unknown type in extra places: ' + r['type'])
            out.append((float(r['lat']), float(r['lon']), r['type'], r['name'].strip()))
    return [p for p in out if bb[0] <= p[1] <= bb[2] and bb[1] <= p[0] <= bb[3]]


def dedupe(pois):
    seen, out = defaultdict(list), []
    for p in pois:
        k = (p[2], re.sub(r'\W', '', p[3].lower()))
        lim = 60 if not p[3] else 120
        if any(dist(p, q) < lim for q in seen[k]): continue
        seen[k].append(p); out.append(p)
    return out


def build(src, out, rid, title, bb, args):
    t0 = time.time(); rd = Reader(bb)
    rd.apply_file(src, locations=True, idx='flex_mem')
    names = Names()
    pois = dedupe(rd.pois + extra_pois(args, bb))
    seen = set()
    for r in rd.roads:      # searchable street names, once per ~2 km
        if r[1] <= 8 and r[7] and not re.match(r'^[\d\W]+$', r[7]):
            m = r[8][len(r[8]) // 2]; k = (r[7], round(m[1] * 50), round(m[2] * 50))
            if k not in seen: seen.add(k); pois.append((m[1], m[2], 'street', r[7]))
    s, stat = graph(rd.roads, rd.restr, names, bb)
    ts, nt = tiles(rd, pois, bb); s.update(ts)
    s['pois'] = be(array('i', [v for p in pois for v in (round(p[0] * 1e6), round(p[1] * 1e6), CATID[p[2]], names(p[3]))]))
    enc = [n.encode() for n in names.l]; off = [0]
    for e in enc: off.append(off[-1] + len(e))
    s['noff'] = be(array('i', off)); s['names'] = b''.join(enc)
    meta = dict(v=1, id=rid, title=title, bbox=bb, date=time.strftime('%Y-%m-%d'), tilesCount=nt, pois=len(pois), namesCount=len(enc), **stat)
    meta['count'] = {c: sum(1 for p in pois if p[2] == c) for c in CATS}
    sec, body = {}, bytearray()
    for k, v in s.items():
        body += b'\0' * (-len(body) % 8); sec[k] = [len(body), len(v)]; body += v
    meta['sec'] = sec
    m = json.dumps(meta, ensure_ascii=False).encode(); m += b' ' * (-(len(m)) % 8)
    os.makedirs(out, exist_ok=True); fn = os.path.join(out, rid + '.rfj')
    with open(fn, 'wb') as f: f.write(b'RFJ1' + struct.pack('>i', len(m)) + m + body)
    print('%s: %.1f MB, %d edges, %d places, %.0fs' % (fn, os.path.getsize(fn) / 1e6, stat['edges'], len(pois), time.time() - t0), flush=True)
    return dict(id=rid, title=title, size=os.path.getsize(fn), date=meta['date'], pois=len(pois), file=rid + '.rfj')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('src'); ap.add_argument('out'); ap.add_argument('--regions', required=True)
    ap.add_argument('--only'); ap.add_argument('--overture'); ap.add_argument('--extra')
    a = ap.parse_args(); ip = os.path.join(a.out, 'index.json')
    idx = json.load(open(ip, encoding='utf-8')) if os.path.exists(ip) else []
    for r in json.load(open(a.regions, encoding='utf-8')):
        if a.only and r['id'] not in a.only.split(','): continue
        idx = [x for x in idx if x['id'] != r['id']]
        idx.append(build(a.src, a.out, r['id'], r['title'], r['bbox'], a))
    json.dump(idx, open(ip, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
