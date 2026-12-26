"""Buscador Convocatorias: dibujo, pintura, escultura e historia del arte.

Revisa BOE, BOCM (Madrid), Canal Oposiciones, Colejobs y Hacesfalta y deja el
resultado en web/resultados.json, que es lo que lee la aplicación.

  python buscador.py                 busca y guarda web/resultados.json
  python buscador.py --servir 8780   abre la app en este ordenador (cada petición busca de nuevo)

Solo usa la librería estándar. Los anuncios ya leídos se guardan en cache.json
para no volver a descargarlos.
"""
import datetime as dt
import html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
WEB = RAIZ / "web"
CACHE = RAIZ / "cache.json"
SALIDA = WEB / "resultados.json"
UA = "Mozilla/5.0 (compatible; BuscadorConvocatorias/1.0)"
VERSION = 5          # subirlo obliga a releer los anuncios guardados
DIAS = 35            # días de boletines que se revisan
DIAS_SIN_PLAZO = 60  # cuánto se conserva un anuncio que no dice cuándo cierra

I = re.I
# --- Qué es «lo suyo» ---
ARTE = re.compile(
    r"\bdibujo\b(?! (?:industrial|asistido))|\bpl[aá]stica\b(?! y reparadora)|artes? pl[aá]stic[ao]s?|bellas artes|"
    r"historia del arte|educaci[oó]n art[ií]stica|\bescultur|\bescultor|artes aplicadas|\bcer[aá]mica\b|"
    r"\bgrabado\b(?! (?:de datos|en))|arteterap|artes? visual|\bacuarela|\bvisual arts?\b|\bart (?:&|and) design\b|\bart teacher|teacher of art\b|"
    r"(?:taller(?:es)?|monitor[a-z/()]*|profesor[a-z/()]*|maestr[a-z/()]*|clases?|escuela|especialidad|t[eé]cnic[a-z/()]*) (?:municipal(?:es)? )?(?:de |en )?(?:taller(?:es)? (?:de )?)?(?:pintura|manualidades|arte|artes|artesan[ií]a|ilustraci[oó]n)\b", I)
MUSEO = re.compile(r"\bmuseos?\b|museol|museog|conservador[a-z/]* de|sala de exposiciones|(?:gestor|programador)[a-z/]* cultural|t[eé]cnic[a-z/]* (?:de|en|superior(?: de)?|medio de) (?:gesti[oó]n )?cultur|restauraci[oó]n de (?:bienes|obras de arte)|(?:agente|t[eé]cnic[a-z/]*|restaurador[a-z/]*|gestor[a-z/]*) (?:de |en |del )?patrimonio (?:del arte|hist[oó]rico|cultural)", I)
TALLER = re.compile(r"\btallerista|animador[a-z/]* (?:socio)?-?cultural|animaci[oó]n sociocultural|monitor[a-z/]* (?:de )?(?:cultural|sociocultural|mayores)|centro taller|universidad popular|(?:profesor|maestr|monitor|educador)[a-z/]* de (?:personas )?adult|taller(?:es)? (?:ocupacional|creativ|art[ií]stic|para mayores)", I)
AFIN = re.compile(r"geograf[ií]a e historia|geograf[ií]a (?:y|e) historia|ciencias sociales|\bhumanidades\b|tecnolog[ií]a y dibujo|\bhistoria\b", I)
DOCENTE = re.compile(r"cuerpos? de profesor(?:es|as)[^.;]{0,60}(?:ense[ñn]anza secundaria|artes pl[aá]sticas)|profesor(?:es|as) de ense[ñn]anza secundaria|profesor(?:es|as) de artes pl[aá]sticas|cuerpos docentes(?! universitarios)", I)
NO = re.compile(r"carrocer|chapa y pintura|pintura y chapa|pintor de obra|cirug[ií]a pl[aá]stica|pl[aá]stica y reparadora", I)
# Anuncios que ya no sirven para apuntarse
TRAMITE = re.compile(r"relaci[oó]n (?:definitiva|provisional|de (?:aspirantes|personas|aprobad))|lista(?:do)?s? (?:definitiv|provisional|de (?:admitid|aprobad))|aprobad[oa]s?\b.*fase|se nombra|nombramiento|adjudica|composici[oó]n del tribunal|fecha del primer ejercicio|libre designaci[oó]n|catedr[aá]tic[oa]s? de universidad|desiert|corre(?:cci[oó]n|gir|gen)(?: de)? errores|modifica la composici|[oó]rgano de selecci[oó]n|comisi[oó]n permanente|se emplaza|\bpremios?\b|relaci[oó]n complementaria|contencioso|acceso al cuerpo de catedr[aá]tic|concurso de traslados|cuerpos docentes universitarios|convocatoria contrato|bien de inter[eé]s", I)

NUM = {"cinco": 5, "siete": 7, "ocho": 8, "diez": 10, "quince": 15, "veinte": 20, "treinta": 30, "un mes": 30}
FESTIVOS = {(1, 1), (1, 6), (5, 1), (8, 15), (10, 12), (11, 1), (12, 6), (12, 8), (12, 25)}


def hoy():
    return dt.date.today()


def descargar(url, tipo="text", timeout=20):
    acepta = {"json": "application/json", "xml": "application/xml,text/xml,*/*"}.get(tipo, "text/html,*/*")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": acepta})
    for intento in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if tipo == "json":
                    return json.loads(b)
                if tipo == "xml":
                    return b
                return b.decode(r.headers.get_content_charset() or "utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code < 500 or intento == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if intento == 2:
                raise
        time.sleep(1)


def limpiar(t):
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", t or "", flags=re.S | I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def corta(t, n=230):
    t = t.strip(" .,;:–-")
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


# ---------- Plazos ----------
PLAZO = re.compile(r"\b(\d{1,2}|cinco|siete|ocho|diez|quince|veinte|treinta)\s*(?:\(\d+\)\s*)?d[ií]as?\s*(h[aá]biles|naturales)?|\b(un mes)\b", I)


def pascua(a):
    b, c = a % 19, a // 100
    d = (19 * b + c - c // 4 - (c - (c + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (c % 4) + 2 * (a % 100 // 4) - d - a % 100 % 4) % 7
    f = d + e - 7 * ((b + 11 * d + 22 * e) // 451) + 114
    return dt.date(a, f // 31, f % 31 + 1)


def habil(d):
    return d.weekday() < 5 and (d.month, d.day) not in FESTIVOS and d != pascua(d.year) - dt.timedelta(2)


def calcular_cierre(texto, publicado):
    """Fecha aproximada: cuenta los días del plazo desde la publicación, sin festivos locales."""
    m = PLAZO.search(texto)
    if not m or not publicado:
        return None
    n = NUM.get((m.group(1) or m.group(3)).lower()) or int(m.group(1))
    d = publicado
    if m.group(3) or (m.group(2) or "").lower().startswith("n"):
        d += dt.timedelta(n)
        while not habil(d):
            d += dt.timedelta(1)
        return d
    while n:
        d += dt.timedelta(1)
        n -= habil(d)
    return d


def frase_plazo(texto):
    m = re.search(r"[^.]*plazo[^.]{0,80}(?:solicitud|instancia|presentaci[oó]n|inscripci[oó]n)[^.]*", texto, I)
    return corta(m.group(0), 260) if m and PLAZO.search(m.group(0)) else ""


# ---------- Clasificación ----------
def es_madrid(*textos):
    return bool(re.search(r"\bmadrid\b", " ".join(t for t in textos if t), I))


def categoria(t, colegio=False):
    if colegio:
        return "colegios"
    if re.search(r"ense[ñn]anza secundaria|educaci[oó]n secundaria|\(secundaria\)", t, I):
        return "secundaria"
    if re.search(r"artes pl[aá]sticas y dise[ñn]o|escuelas? de arte\b", t, I):
        return "artes"
    if MUSEO.search(t) and not re.search(r"taller|monitor|profesor", t, I):
        return "museos"
    return "talleres"


def trozo(texto, rx):
    """La frase del anuncio donde aparece lo que buscamos."""
    m = rx.search(texto)
    if not m:
        return ""
    ini = max(texto.rfind(c, 0, m.start()) for c in (". ", ": ", "; ", "– ")) + 2
    if m.start() - ini > 160:
        ini = texto.rfind(" ", 0, m.start() - 110) + 1
    fin = min([p for p in (texto.find(c, m.end()) for c in (". ", "; ")) if p > 0] or [m.end() + 120])
    return corta(texto[ini:min(fin, m.end() + 140)], 240)


def analizar_boletin(titulo, texto, publicado, fuente, url, id_, entidad):
    """Devuelve el anuncio si es de lo suyo, o None."""
    if TRAMITE.search(titulo):
        return None
    docente = bool(DOCENTE.search(titulo))
    zona = texto if docente or len(texto) < 6000 else texto[:2500]
    zona = re.sub(r"(?:sala|sal[oó]n|sede|calle|plaza|avenida|paseo)[^.;,]{0,20} del? museo", " ", zona, flags=I)
    base = titulo + " . " + zona
    if "referente a la convocatoria" in titulo:
        # el nombre del organismo («Fundación de Artes Plásticas...») no dice nada de la plaza
        zona = zona.split("proveer:", 1)[-1]
        base = zona
    base = NO.sub(" ", base)
    nota, afinidad = "", "directa"
    if ARTE.search(base):
        rx = ARTE
    elif docente and re.search(r"convoca", titulo, I) and re.search(r"ingreso|acceso|oposici|selectiv|bolsa|lista|interin", titulo, I):
        rx, afinidad, nota = None, "directa", "El anuncio no detalla las especialidades: comprueba si incluye Dibujo."
        if len(texto) > 6000:
            return None  # anuncio completo y Dibujo no aparece
    elif MUSEO.search(base):
        rx, afinidad = MUSEO, "afin"
    elif TALLER.search(base):
        rx, afinidad = TALLER, "afin"
    else:
        return None
    if not (rx is None or re.search(r"plaza|convoca|bolsa|selectiv|contrataci|concurso|puesto", base, I)):
        return None
    det = trozo(zona, rx) if rx else ""
    if re.search(r"promoci[oó]n interna", det, I) and not re.search("libre", det, I):
        return None
    plazo = frase_plazo(texto)
    cierre, pendiente = None, False
    m = re.search(r"plazo[^.]{0,160}hasta el (?:d[ií]a )?(\d{1,2}) de (\w+) de (\d{4})", texto, I)
    if m and m[2].lower() in MESES:
        cierre = dt.date(int(m[3]), MESES[m[2].lower()], int(m[1]))
        plazo = f"Hasta el {m[1]} de {m[2].lower()} de {m[3]}"
    elif plazo:
        en_boe = re.search(r"bolet[ií]n oficial del estado|\bboe\b", plazo, I)
        if fuente == "BOCM" and en_boe:
            pendiente = True
        else:
            cierre = calcular_cierre(plazo, publicado)
    return {
        "id": id_, "titulo": titular(titulo, det, texto, docente), "resumen": corta(titulo, 320), "entidad": entidad,
        "lugar": "Madrid" if fuente == "BOCM" else entidad, "madrid": fuente == "BOCM" or es_madrid(entidad, titulo),
        "categoria": categoria(titulo + " " + (det or "")), "afinidad": afinidad, "fuente": fuente, "url": url,
        "publicado": publicado.isoformat(), "plazo": plazo, "cierre": cierre.isoformat() if cierre else "",
        "exacto": bool(m), "pendienteBoe": pendiente, "nota": nota,
    }


def titular(titulo, det, texto, docente):
    if docente:
        que = [n for n, r in (("Secundaria", r"secundaria"), ("Artes Plásticas y Diseño", r"artes pl[aá]sticas y dise[ñn]o")) if re.search(r, titulo + " " + texto, I)]
        clase = "Bolsa de profesorado" if re.search(r"bolsa|interin|sustituci", titulo, I) else "Oposiciones de profesorado"
        return f"{clase}: {' y '.join(que) or 'cuerpos docentes'}" + (" (incluye Dibujo)" if re.search(r"\bdibujo\b", texto, I) else "")
    plaza = r"(?:\w+ plazas?|\d+ plazas?) de "
    if not re.match(plaza, det, I):
        m = re.search(r"proveer: (" + plaza + r"[^.]+)", texto, I)
        det = m[1] if m else ""
    if det:
        det = re.split(r",? (?:perteneciente|de la plantilla|encuadrad|vacante)", det)[0]
        return corta(det)
    m = re.search(r"(?:se convocan?|se publica la convocatoria|convocatoria) (?:de |del |para )?(.*)", titulo, I)
    if m and len(m[1]) > 30 and not re.match(r"proveer (?:una|varias|\w+) plazas?\W*$", m[1], I):
        return corta(m[1][0].upper() + m[1][1:])
    return corta(titulo)


LENGUAS = [("valenciano", r"valencian|alicante|castell[oó]n|\bvalencia\b|dogv"), ("catalán", r"catalu|barcelona|girona|lleida|tarragona|balear|mallorca|menorca|ibiza|eivissa|dogc"),
           ("gallego", r"galicia|coru[ñn]a|\blugo\b|ourense|pontevedra"), ("euskera", r"pa[ií]s vasco|euskadi|bizkaia|gipuzkoa|[aá]lava|vasco")]


def lengua(it):
    t = " ".join((it["lugar"], it["entidad"], it["resumen"]))
    return next((n for n, r in LENGUAS if re.search(r, t, I)), "")


# ---------- Caché ----------
class Cache:
    def __init__(self):
        try:
            d = json.loads(CACHE.read_text("utf-8"))
            self.d = d if d.get("version") == VERSION else {}
        except (OSError, ValueError):
            self.d = {}
        self.d.setdefault("version", VERSION)
        self.d.setdefault("docs", {})   # id -> [fecha, anuncio o None]
        self.d.setdefault("dias", {})   # boletín ya leído por completo -> fecha

    def guardar(self):
        limite = (hoy() - dt.timedelta(DIAS + 40)).isoformat()
        self.d["docs"] = {k: v for k, v in self.d["docs"].items() if v[0] >= limite}
        self.d["dias"] = {k: v for k, v in self.d["dias"].items() if v >= limite}
        CACHE.write_text(json.dumps(self.d, ensure_ascii=False), "utf-8")


def revisar_boletin(nombre, dias, leer_dia, leer_doc, cache, url):
    """dias: [(clave, fecha, dato)]. Lee solo los boletines que aún no se habían leído."""
    faltan = [d for d in dias if d[0] not in cache.d["dias"]]
    fallos = 0
    with ThreadPoolExecutor(6) as ex:
        sumarios = list(ex.map(lambda d: _seguro(leer_dia, d), faltan))
        for d, docs in zip(faltan, sumarios):
            if docs is None:
                fallos += 1
                continue
            nuevos = [x for x in docs if x["id"] not in cache.d["docs"]]
            malos = 0
            for x, r in zip(nuevos, ex.map(lambda x: _seguro(leer_doc, x, d[1]), nuevos)):
                if r is None:
                    malos += 1
                else:
                    cache.d["docs"][x["id"]] = [d[1].isoformat(), r[0]]
            if malos:
                fallos += 1
            elif docs or d[1] < hoy():  # el de hoy puede no haber salido todavía
                cache.d["dias"][d[0]] = d[1].isoformat()
    pre = nombre + ":"
    items = [v[1] for k, v in cache.d["docs"].items() if k.startswith(pre) and v[1]]
    est = {"nombre": nombre, "ok": fallos == 0 or fallos < len(dias) // 2, "url": url, "encontrados": len(items)}
    if fallos:
        est["error"] = f"{fallos} día(s) sin leer; se reintenta en la próxima búsqueda"
    return items, est


def _seguro(f, *a):
    try:
        return f(*a)
    except Exception as e:
        print("  aviso:", type(e).__name__, str(e)[:100], file=sys.stderr)
        return None


# ---------- BOE ----------
def boe_sumario(d):
    try:
        s = descargar(f"https://www.boe.es/datosabiertos/api/boe/sumario/{d[1]:%Y%m%d}", "json")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return []
        raise
    out = []

    def anda(n, seccion="", dep="", epi=""):
        if isinstance(n, list):
            for x in n:
                anda(x, seccion, dep, epi)
        elif isinstance(n, dict):
            if "titulo" in n and "identificador" in n:
                t = str(n["titulo"])
                if seccion.startswith("II") and not re.search(r"nombramiento|situaci", epi + seccion.split("-")[0], I) \
                        and not re.search("universidad", dep, I) and re.search(r"convoca|plaza|selectiv|oposici|bolsa|puesto", t, I) \
                        and not TRAMITE.search(t):
                    out.append({"id": "BOE:" + n["identificador"], "ref": n["identificador"], "titulo": t, "dep": dep})
                return
            for k, v in n.items():
                nom = str(n.get("nombre", ""))
                if k == "departamento":
                    anda(v, nom, dep, epi)
                elif k == "epigrafe":
                    anda(v, seccion, nom, epi)
                elif k == "item":
                    # el nombre del nodo puede ser el del epígrafe o el del departamento
                    anda(v, seccion, dep or nom, nom)
                else:
                    anda(v, seccion, dep, epi)
    anda(s.get("data", {}))
    return out


def boe_doc(x, fecha):
    url = "https://www.boe.es/diario_boe/txt.php?id=" + x["ref"]
    s = descargar(url)
    i = s.find('id="textoxslt"')
    j = s.find('class="enlaces-subir"', i) if i > 0 else -1
    txt = limpiar(s[i + 15:j if j > 0 else None]).lstrip("> ") if i > 0 else ""
    m = re.search(r"\bdel? (?:la |el )?((?:Ayuntamiento|Diputaci[oó]n|Cabildo|Consejo Insular|Consell|Conselleria|Consorcio|Consejer[ií]a|Comarca|Mancomunidad|Patronato|Fundaci[oó]n|Museo|Direcci[oó]n General)[^,]*(?:\([^)]*\))?)", x["titulo"])
    ent = m.group(1) if m else x["dep"].capitalize()
    if not re.search(r"administraci[oó]n local|ministerio", x["dep"], I) and x["dep"] and not m:
        ent = x["dep"].title()
    elif re.search("comunidad", x["dep"], I):
        ent += " · " + x["dep"].title()
    if re.search("Generalitat Valenciana", txt[:900]) and re.search("conselleria", x["titulo"], I):
        ent = "Generalitat Valenciana · Conselleria de Educación"
    return [analizar_boletin(x["titulo"], txt, fecha, "BOE", url, x["id"], corta(ent, 110))]


def boe(cache):
    dias = [(f"boe{f:%Y%m%d}", f) for f in (hoy() - dt.timedelta(i) for i in range(DIAS)) if f.weekday() != 6]
    return revisar_boletin("BOE", dias, boe_sumario, boe_doc, cache, "https://www.boe.es/")


# ---------- BOCM ----------
def bocm_sumario(d):
    f, num = d[1], d[2]
    raiz = ET.fromstring(descargar(f"https://www.bocm.es/boletin/CM_Boletin_BOCM/{f:%Y/%m/%d}/BOCM-{f:%Y%m%d}{num}.xml", "xml"))
    out = []
    for ap in raiz.iter("seccion"):
        for org in ap.iter("organismo"):
            for it in org.iter("disposicion"):
                t = re.sub(r"\s+", " ", it.findtext("titulo") or "")
                if re.search(r"convocatoria|personal|selectiv|bolsa|empleo|oposici|plaza|bases|concurso", t, I) and not TRAMITE.search(t) \
                        and not re.search(r"convenio|subvenci|licitaci|ayudas|contrataci[oó]n de obras", t, I):
                    ide = it.findtext("identificador")
                    out.append({"id": "BOCM:" + ide, "titulo": t, "dep": org.get("nombre") or "",
                                "xml": it.findtext("url_xml"), "url": it.findtext("url_html")})
    return out


def bocm_doc(x, fecha):
    raiz = ET.fromstring(descargar(x["xml"], "xml"))
    txt = re.sub(r"\s+", " ", " ".join((raiz.find("texto") if raiz.find("texto") is not None else raiz).itertext()))
    dep = x["dep"].strip()
    ent = dep.capitalize().replace("consejería", "Consejería") if dep.isupper() else dep
    if re.search(r"^III|ADMINISTRACI[OÓ]N LOCAL", txt[:200]) and not re.match("ayunt|mancom", ent, I):
        ent = "Ayuntamiento de " + dep.title()
    return [analizar_boletin(x["titulo"], txt, fecha, "BOCM", x["url"], x["id"], corta(ent, 110))]


def bocm(cache):
    rss = descargar("https://www.bocm.es/boletines.rss")
    dias = []
    for f, n in dict.fromkeys(re.findall(r"/boletin/bocm-(\d{8})-(\d+)", rss)):
        dias.append((f"bocm{f}", dt.datetime.strptime(f, "%Y%m%d").date(), n))
    return revisar_boletin("BOCM", dias, bocm_sumario, bocm_doc, cache, "https://www.bocm.es/")


# ---------- Canal Oposiciones (recoge boletines provinciales y autonómicos) ----------
CANAL = {
    187: ("profesor_de_dibujo_secundaria", "directa"), 154: ("profesor_educacion_secundaria", "general"),
    319: ("profesores_de_artes_plasticas_y_diseno", "directa"), 351: ("maestros_de_taller_de_artes_plasticas_y_diseno", "directa"),
    1202: ("catedraticos_de_artes_plasticas_y_diseno", "directa"), 1102: ("tecnico_medio_de_artes_plasticas", "directa"),
    1516: ("monitor_a_de_taller_de_pintura", "directa"), 1518: ("monitor_a_de_taller_de_ceramica", "directa"),
    4005: ("monitor_de_talla_y_escultura", "directa"), 3889: ("monitor_de_bordados_y_manualidades", "directa"),
    1288: ("maestro_de_pintura_y_dibujo", "directa"), 4260: ("profesor_a_de_pintura", "directa"),
    1332: ("profesor_a_de_ceramica", "directa"), 4451: ("profesor_a_de_artes_y_oficios", "directa"),
    3878: ("tecnico_de_bellas_artes", "directa"), 1508: ("tecnico_a_de_patrimonio_del_arte", "directa"),
    953: ("conservadores_de_museos", "afin"), 261: ("ayudante_de_museo", "afin"), 413: ("auxiliares_de_museos", "afin"),
    4285: ("tecnico_en_gestion_de_museo", "afin"), 1760: ("monitor_cultural", "afin"), 1574: ("animador_sociocultural", "afin"),
}


def canal_pagina(num):
    slug, afinidad = CANAL[num]
    base = f"https://www.canaloposiciones.com/ultimas_oposiciones_{slug}-pro{num}ap1.htm"
    s = descargar(base)
    res = []
    for b in re.split(r'(?=<div id="\d+" class="d-flex text-muted)', s)[1:]:
        ide = re.match(r'<div id="(\d+)"', b).group(1)
        tit = limpiar((re.search(r"<strong class=\"d-block[^>]*>(.*?)</strong>", b, re.S) or [0, ""])[1])
        campo = lambda n: limpiar((re.search(rf"<strong>{n}:? *</strong>(.*?)</span>", b, re.S) or [0, ""])[1])
        m = re.search(r"publicaci[oó]n:\s*(\d\d)/(\d\d)/(\d{4})", limpiar(b))
        if not tit or not m:
            continue
        pub = dt.date(int(m[3]), int(m[2]), int(m[1]))
        plazo = limpiar((re.search(r"Plazo inscripci[oó]n:(.*?)</span>", b, re.S) or [0, ""])[1])
        conv, prov, amb = campo("Convocante"), campo("Provincia"), campo("[ÁA]mbito")
        prov = "" if prov in ("0", "Sin especificar") else prov
        enlace = re.search(r'Origen:.*?href="([^"]+)"', b, re.S)
        origen = campo("Origen")
        if re.search(r"promoci[oó]n interna", tit, I):
            continue
        prevista = bool(re.search("oferta de empleo", tit, I))
        cierre, pend = None, False
        fija = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", plazo)
        if fija:
            try:
                cierre = dt.date(int(fija[3]), int(fija[2]), int(fija[1]))
            except ValueError:
                pass
        elif not prevista and PLAZO.search(plazo):
            if re.search(r"\bBOE\b|bolet[ií]n oficial del estado", plazo, I) and not re.search(r"\bBOE\b", origen):
                pend = True
            else:
                cierre = calcular_cierre(plazo, pub)
        partes = tit.split(": ", 1)
        nombre = (partes[1] if len(partes) == 2 else tit)
        if conv and nombre.endswith(conv):
            nombre = nombre[: -len(conv)].strip()
        res.append({
            "id": "canal:" + ide, "titulo": corta(nombre), "resumen": corta(tit, 320), "entidad": corta(conv, 110),
            "lugar": prov or amb, "madrid": es_madrid(prov, amb, conv),
            "categoria": "secundaria" if num in (187, 154) and not re.search("artes pl[aá]sticas", nombre, I) else categoria(slug.replace("_", " ") + " " + nombre),
            "afinidad": "directa" if afinidad == "general" else afinidad, "fuente": "Canal Oposiciones", "origen": corta(origen, 60),
            "url": html.unescape(enlace.group(1)) if enlace else base, "publicado": pub.isoformat(), "plazo": corta(plazo, 260),
            "cierre": cierre.isoformat() if cierre else "", "exacto": bool(fija and cierre), "pendienteBoe": pend, "prevista": prevista,
            "nota": "Plazas de Secundaria en general: comprueba si incluye Dibujo." if afinidad == "general" else "",
        })
    return res


def canal(cache):
    items, fallos = [], 0
    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(lambda n: _seguro(canal_pagina, n), CANAL):
            if r is None:
                fallos += 1
            else:
                items += r
    est = {"nombre": "Canal Oposiciones", "ok": fallos < len(CANAL) / 2, "url": "https://www.canaloposiciones.com/ultimas_oposiciones/"}
    if fallos:
        est["error"] = f"{fallos} páginas sin leer"
    return items, est


# ---------- Colejobs (colegios concertados y privados) ----------
MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(), 1)}


def colejobs(cache):
    base = "https://www.colejobs.es/"
    s = descargar(base + "ofertas-de-empleo/")
    n = max([int(x) for x in re.findall(r"paginador/\d+-(\d+)/", s)] or [1])
    pags, fallos = [s], 0
    for i in range(2, min(n, 12) + 1):
        p = _seguro(descargar, f"{base}ofertas-de-empleo/paginador/{i}-{n}/")
        if p is None:
            fallos += 1
        else:
            pags.append(p)
    res, total = {}, 0
    for p in pags:
        for a in re.findall(r"<article>(.*?)</article>", p, re.S):
            href = re.search(r'href="(ofertas-de-empleo/[^"]+)"', a)
            tit = limpiar((re.search(r"<h3>(.*?)</h3>", a, re.S) or [0, ""])[1])
            if not href or not tit:
                continue
            total += 1
            directa = ARTE.search(tit) or re.search(r"\barte?s?\b(?! esc)", tit, I)
            if not (directa or AFIN.search(tit)):
                continue
            m = re.search(r"(\d{1,2}) (\w+) de (\d{4})", limpiar(a))
            pub = dt.date(int(m[3]), MESES[m[2].lower()], int(m[1])) if m and m[2].lower() in MESES else None
            meta = [x.strip() for x in limpiar((re.search(r'<p class="meta">(.*?)</p>', a, re.S) or [0, ""])[1]).split("|")]
            u = urllib.parse.urljoin(base, href[1])
            res[u] = {
                "id": "cole:" + u.rstrip("/").rsplit("-", 1)[-1], "titulo": tit.capitalize() if tit.isupper() else tit,
                "resumen": " · ".join(x for x in meta[1:] if x), "entidad": limpiar((re.search(r"<h4>(.*?)</h4>", a, re.S) or [0, ""])[1]),
                "lugar": meta[0], "madrid": es_madrid(meta[0]), "categoria": "colegios", "afinidad": "directa" if directa else "afin",
                "fuente": "Colejobs", "url": u, "publicado": pub.isoformat() if pub else "", "plazo": "", "cierre": "", "nota": "",
                "abierta": True,
            }
    if not total:
        raise RuntimeError("la página ha cambiado y no se han podido leer las ofertas")
    est = {"nombre": "Colejobs (colegios)", "ok": True, "url": base + "ofertas-de-empleo/", "revisadas": total}
    if fallos:
        est["error"] = f"{fallos} páginas sin leer"
    return list(res.values()), est


# ---------- Hacesfalta (fundaciones y ONG: talleres, mayores, discapacidad) ----------
def hacesfalta(cache):
    base = "https://www.hacesfalta.org/oportunidades/remuneradas/"
    with ThreadPoolExecutor(3) as ex:
        pags = list(ex.map(lambda i: _seguro(descargar, base + (f"Default.aspx?pageIndex={i}" if i > 1 else "")), range(1, 13)))
    res, total = {}, 0
    for p in filter(None, pags):
        for b in re.split(r'(?=<div id="[^"]*marcoItem_\d+")', p)[1:]:
            m = re.search(r'<a href="(/oportunidades/remuneradas/detalle/[^"]+/(\d+))"[^>]*lkTitulo[^>]*>(.*?)</a>', b, re.S)
            if not m:
                continue
            total += 1
            tit = limpiar(m[3])
            desc = limpiar((re.search(r'<p class="[^"]*descripcion[^"]*">(.*?)</p>', b, re.S) or [0, ""])[1])
            ong = re.search(r'aOng_\d+">(.*?)</a>\s*\|(.*?)</p>', b, re.S)
            directa = ARTE.search(tit + " . " + desc)
            if not (directa or TALLER.search(tit) or MUSEO.search(tit)):
                continue
            lugar = limpiar(ong[2]) if ong else ""
            lugar = (re.search(r"\(([^)]+)\)", lugar) or [0, lugar])[1]
            res[m[2]] = {
                "id": "hf:" + m[2], "titulo": tit, "resumen": corta(desc, 320), "entidad": limpiar(ong[1]) if ong else "", "lugar": lugar,
                "madrid": es_madrid(lugar), "categoria": "museos" if MUSEO.search(tit) else "talleres", "afinidad": "directa" if directa else "afin",
                "fuente": "Hacesfalta", "url": "https://www.hacesfalta.org" + m[1], "publicado": "", "plazo": "", "cierre": "", "nota": "",
                "abierta": True,
            }
    if not total:
        raise RuntimeError("la página ha cambiado y no se han podido leer las ofertas")
    return list(res.values()), {"nombre": "Hacesfalta (talleres y mayores)", "ok": True, "url": base, "revisadas": total}


# ---------- Todo junto ----------
def vigente(it):
    if it["cierre"]:
        return it["cierre"] >= hoy().isoformat()
    if it.get("abierta"):
        return True
    margen = 150 if it.get("pendienteBoe") or it.get("prevista") else DIAS_SIN_PLAZO
    return it["publicado"] >= (hoy() - dt.timedelta(margen)).isoformat()


def buscar():
    cache = Cache()
    fuentes = [("BOE", boe, "https://www.boe.es/"), ("BOCM", bocm, "https://www.bocm.es/"),
               ("Canal Oposiciones", canal, "https://www.canaloposiciones.com/"),
               ("Colejobs (colegios)", colejobs, "https://www.colejobs.es/ofertas-de-empleo/"),
               ("Hacesfalta (talleres y mayores)", hacesfalta, "https://www.hacesfalta.org/oportunidades/remuneradas/")]
    items, estado = {}, []
    try:
        anterior = json.loads(SALIDA.read_text("utf-8"))
        previos = anterior["items"]
        ultimo_ok = {f["nombre"]: f.get("ultimoOk") or anterior["revisado"] for f in anterior["fuentes"]}
    except (OSError, ValueError, KeyError):
        previos, ultimo_ok = [], {}
    ahora = dt.datetime.now(dt.timezone.utc)

    def una(f):
        try:
            return f[1](cache)
        except Exception as e:
            print("  fallo en", f[0], e, file=sys.stderr)
            # si una web no responde, se conserva lo último que dio, como mucho 5 días
            ult = ultimo_ok.get(f[0], "")
            vale = ult >= (ahora - dt.timedelta(5)).isoformat()
            return [i for i in previos if vale and f[0].startswith(i["fuente"])], {
                "nombre": f[0], "ok": False, "url": f[2], "ultimoOk": ult, "error": "No ha respondido", "detalle": f"{type(e).__name__}: {e}"[:120]}
    with ThreadPoolExecutor(len(fuentes)) as ex:
        for its, est in ex.map(una, fuentes):
            its = [i for i in its if vigente(i)]
            est["encontrados"] = len(its)
            if est["ok"]:
                est["ultimoOk"] = ahora.isoformat(timespec="seconds")
            estado.append(est)
            for i in its:
                items.setdefault(i["id"], i)
    cache.guardar()
    # el mismo anuncio puede salir en el BOE y en Canal Oposiciones: manda el boletín
    refs = {m[0] for i in items.values() if i["fuente"] in ("BOE", "BOCM") for m in [re.search(r"BOE-A-\d+-\d+|BOCM-\d+-\d+", i["id"])] if m}
    lista = [i for i in items.values() if i["fuente"] in ("BOE", "BOCM") or not any(r in i["url"].upper() for r in refs)]
    for i in lista:
        i["lengua"] = lengua(i)
    lista.sort(key=lambda i: i["publicado"] or hoy().isoformat(), reverse=True)
    return {"revisado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "fuentes": estado, "items": lista}


# ---------- Servidor para probar en el ordenador ----------
_cerrojo, _memo = threading.Lock(), {"t": 0, "d": None}


class Manejador(SimpleHTTPRequestHandler):
    def do_GET(self):
        if urllib.parse.urlparse(self.path).path != "/resultados.json":
            return super().do_GET()
        with _cerrojo:
            if time.time() - _memo["t"] > 300:
                _memo.update(d=buscar(), t=time.time())
                SALIDA.write_text(json.dumps(_memo["d"], ensure_ascii=False, indent=1), "utf-8")
        b = json.dumps(_memo["d"], ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        if s:
            s.reconfigure(encoding="utf-8")
    WEB.mkdir(exist_ok=True)
    if "--servir" in sys.argv:
        puerto = int((sys.argv[sys.argv.index("--servir") + 1:] or ["8780"])[0])
        print(f"http://localhost:{puerto}")
        servidor = ThreadingHTTPServer(("127.0.0.1", puerto), partial(Manejador, directory=str(WEB)))
        if "--abrir" in sys.argv:
            import webbrowser
            webbrowser.open(f"http://localhost:{puerto}")
        servidor.serve_forever()
    r = buscar()
    SALIDA.write_text(json.dumps(r, ensure_ascii=False, indent=1), "utf-8")
    for f in r["fuentes"]:
        print("OK " if f["ok"] else "ERR", f["nombre"], f["encontrados"], f.get("error", ""))
    for i in r["items"]:
        print(("M" if i["madrid"] else " "), i["afinidad"][:3], i["categoria"][:5], i["fuente"][:5], i["publicado"], "->", i["cierre"] or ("pend.BOE" if i.get("pendienteBoe") else "-"), "|", i["entidad"][:45], "|", i["titulo"][:150])
