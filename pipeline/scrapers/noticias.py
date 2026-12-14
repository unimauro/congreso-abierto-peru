"""Titulares de prensa recientes sobre cada congresista 2026–2031 → web/noticias.json.

Fuente: búsqueda RSS de Google Noticias (Perú, español), últimos 90 días, con el nombre de pila +
apellido paterno o los dos apellidos, acotada a "diputado/senador/congresista". Se guarda solo
titular, medio, fecha y enlace a la nota original (nunca el texto). Para reducir homónimos, el
titular debe contener el apellido paterno; se descartan redes sociales y videos.

Corre en la laptop (refresco diario): Google limita IPs de datacenter.

    python -m pipeline.scrapers.noticias
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from pipeline.common.http import build_session  # noqa: E402

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BIC = os.path.join(RAIZ, "web", "bicameral.json")
OUT = os.path.join(RAIZ, "web", "noticias.json")
RSS = "https://news.google.com/rss/search?q={q}&hl=es-419&gl=PE&ceid=PE:es-419"
MAX_ITEMS = 10
DIAS = 90
EXCLUIR = re.compile(r"facebook|youtube|tiktok|instagram|twitter|^x$|linkedin|threads|scribd|spotify", re.I)
# Apellidos muy frecuentes en el Perú: con ellos el titular debe traer ambos apellidos, o el nombre
# de pila + apellido junto con el cargo, para no mezclar homónimos (p. ej. "Marco Flores", bailarín).
COMUNES = set("""quispe flores sanchez rodriguez garcia ramos torres mendoza chavez huaman diaz rojas castillo vasquez
lopez gonzales gonzalez perez ramirez mamani gutierrez espinoza cruz vargas fernandez alvarez martinez hernandez condori
castro salazar rios romero morales cordova paredes ortiz delgado silva reyes vega soto medina nunez villanueva leon huamani
jimenez ruiz herrera aguilar campos navarro rivera palomino zegarra valdivia apaza ccama lima mendez guerrero""".split())
CARGO = re.compile(r"diputad|senador|congresist|parlamentari|bancada|legislador|vocer", re.I)

# Temas frecuentes en titulares (para el resumen; indicativo).
TEMAS = {
    "Fiscalización y censuras": r"censura|interpelaci|vacanc|moci[oó]n|fiscaliz|investigaci[oó]n",
    "Denuncias y controversias": r"denuncia|fiscal[ií]a|acusa|esc[aá]ndalo|pol[eé]mica|investigad|recorte|mochasueldo|sancion",
    "Minería y Reinfo": r"miner|reinfo",
    "Economía y presupuesto": r"presupuesto|econom|tribut|impuesto|mef\b|pension|afp",
    "Seguridad": r"seguridad|crimen|extorsi|polic[ií]a|delincu",
    "Salud y educación": r"salud|hospital|essalud|educaci|universi|docente",
    "Elecciones y reformas": r"elecci|electoral|reforma|bicameral|reelecci",
}


def plano(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def consulta(nombre: str) -> tuple[str, str]:
    ap, _, nom = nombre.partition(",")
    aps = ap.strip().split()
    pila = nom.strip().split()[:1]
    pat = aps[0] if aps else ""
    # apellidos compuestos ("DE LA CRUZ", "DEL ÁGUILA"): se toma el bloque completo
    m = re.match(r"((?:DE |DEL |DE LA |DE LOS |LA )?\S+)", ap.strip(), re.I)
    if m:
        pat = m[1]
    formas = [f'"{" ".join(pila + [pat]).title()}"', f'"{" ".join(aps[:2]).title()}"'] if len(aps) >= 2 else [f'"{" ".join(pila + [pat]).title()}"']
    q = f'({" OR ".join(formas)}) (diputado OR diputada OR senador OR senadora OR congresista OR congreso) when:{DIAS}d'
    return q, pat, [plano(x) for x in aps[:2]], plano(" ".join(pila + [pat]))


def temas_de(titulos: list[str]) -> list[str]:
    cuenta = {t: sum(1 for x in titulos if re.search(p, plano(x))) for t, p in TEMAS.items()}
    return [t for t, n in sorted(cuenta.items(), key=lambda x: -x[1]) if n >= 2][:3]


def buscar(s, m: dict) -> dict:
    q, pat, apes, corto = consulta(m["nombre"])
    r = s.get(RSS.format(q=quote(q)), timeout=30)
    r.raise_for_status()
    raiz = ET.fromstring(r.content)
    clave = plano(pat).split()[-1]
    comun = clave in COMUNES or len(clave) <= 4

    def es_el(t: str) -> bool:
        t = plano(t)
        if clave not in t:
            return False
        if not comun:
            return True
        return all(a in t for a in apes) or (corto in t and bool(CARGO.search(t)))
    vistos, items = set(), []
    for it in raiz.findall(".//item"):
        fuente = (it.findtext("source") or "").strip()
        titulo = (it.findtext("title") or "").strip()
        if fuente and titulo.endswith(" - " + fuente):
            titulo = titulo[: -len(fuente) - 3].strip()
        if not titulo or EXCLUIR.search(fuente) or not es_el(titulo):
            continue
        k = plano(titulo)[:80]
        if k in vistos:
            continue
        vistos.add(k)
        try:
            fecha = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).date().isoformat()
        except Exception:
            continue
        items.append({"fecha": fecha, "titulo": titulo, "medio": fuente, "url": it.findtext("link")})
    items.sort(key=lambda x: x["fecha"], reverse=True)
    medios = {}
    for x in items:
        medios[x["medio"]] = medios.get(x["medio"], 0) + 1
    return {"camara": m["camara"], "nombre": m["nombre"], "total": len(items),
            "medios": sorted(medios.items(), key=lambda x: -x[1])[:5],
            "temas": temas_de([x["titulo"] for x in items]), "items": items[:MAX_ITEMS]}


def main() -> int:
    bic = json.load(open(BIC, encoding="utf-8"))
    try:
        previo = {(c["camara"], c["nombre"]): c for c in json.load(open(OUT, encoding="utf-8"))["congresistas"]}
    except (FileNotFoundError, ValueError, KeyError):
        previo = {}
    s = build_session(timeout=30)
    s.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
    out, fallos = [], 0
    t0 = time.time()
    for i, m in enumerate(bic["congresistas"], 1):
        try:
            out.append(buscar(s, m))
        except Exception as ex:
            fallos += 1
            if (m["camara"], m["nombre"]) in previo:  # se conserva lo anterior si la búsqueda falla
                out.append(previo[(m["camara"], m["nombre"])])
            print(f"  [!] {m['nombre']}: {ex}", file=sys.stderr)
        if i % 25 == 0:
            print(f"  {i}/{len(bic['congresistas'])} ({time.time() - t0:.0f}s)", file=sys.stderr)
        time.sleep(1.2)
    if fallos > len(bic["congresistas"]) // 2:
        print(f"[!] {fallos} búsquedas fallaron (¿Google bloqueó?); se conserva {OUT}", file=sys.stderr)
        return 0
    doc = {"meta": {"generado": datetime.now(timezone.utc).date().isoformat(), "dias": DIAS,
                    "fuente": "Google Noticias (RSS, Perú) — titulares y enlaces a la nota original",
                    "nota": "Titulares recogidos automáticamente de los últimos 90 días que mencionan al congresista por nombre y apellido. "
                            "Pueden colarse homónimos; se muestran solo titular, medio y enlace (el contenido es de cada medio)."},
           "congresistas": out}
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    con = sum(1 for c in out if c["total"])
    print(f"[ok] {OUT}: {sum(c['total'] for c in out)} titulares · {con}/{len(out)} congresistas con notas · {fallos} fallos · {time.time() - t0:.0f}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
