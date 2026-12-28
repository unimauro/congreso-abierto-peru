"""Pasajes y viáticos del Congreso (PTE) → web/viajes.json.

Fuente oficial: Portal de Transparencia Estándar, "Contratación de bienes y servicios → Pasajes y
viáticos" del Congreso (id_entidad=16). Cada fila es un viaje pagado: área/oficina que lo pidió,
usuario (quien viaja), fechas, ruta, pasaje, viáticos, fuente y quién autorizó. Se publica con
~2 meses de rezago y 100 filas por página.

Atribución a congresistas 2026–2031 (solo desde la instalación, 27-jul-2026):
- "propio": el usuario que viaja es el congresista (apellidos + inicio del nombre de pila);
- "despacho": el área/oficina nombra al congresista ("DIPUTADA SADITH PEREZ QUISPE",
  "PEREZ QUISPE JESSICA SADITH"): viaja alguien de su equipo a su pedido.
Lo que corresponde a comisiones, Mesa Directiva o Parlamento Andino queda en los totales generales.

Corre en la laptop (el PTE bloquea IPs de datacenter). Caché por mes en data/viajes/.

    python -m pipeline.scrapers.viajes_pte            # últimos meses (re-descarga los 3 más recientes)
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
from collections import defaultdict
from datetime import date

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE = os.path.join(RAIZ, "data", "viajes")
BIC = os.path.join(RAIZ, "web", "bicameral.json")
OUT = os.path.join(RAIZ, "web", "viajes.json")
URL = ("https://www.transparencia.gob.pe/contrataciones/pte_transparencia_viaticos.aspx?id_entidad=16"
       "&in_anno_consulta={a}&ch_mes_consulta={m:02d}&cbo_tipo_viaje={t}&cbo_ruta_viaje=0&Ver=D&pag={p}")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
INSTALACION = "2026-07-27"
DESDE = (2026, 7)
RECIENTES = 3  # meses que se vuelven a bajar (el PTE completa/corrige con rezago)

# Códigos de aeropuerto frecuentes en las rutas → ciudad
IATA = {"LIM": "Lima", "AQP": "Arequipa", "CUZ": "Cusco", "CIX": "Chiclayo", "TRU": "Trujillo", "PIU": "Piura",
        "TBP": "Tumbes", "JUL": "Juliaca", "TCQ": "Tacna", "AYP": "Ayacucho", "PCL": "Pucallpa", "IQT": "Iquitos",
        "TPP": "Tarapoto", "PEM": "Puerto Maldonado", "JAU": "Jauja", "CJA": "Cajamarca", "HUU": "Huánuco",
        "ANS": "Andahuaylas", "TYL": "Talara", "CHM": "Chimbote", "JJI": "Juanjuí", "ATA": "Huaraz", "ILQ": "Ilo",
        "YMS": "Yurimaguas", "PCL ": "Pucallpa"}


def plano(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z]+", " ", s).strip()


def monto(s: str) -> float:
    s = re.sub(r"[^\d.]", "", (s or "").replace(",", ""))
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def iso(d: str) -> str | None:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", d or "")
    return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" if m else None


def get(url: str, intentos: int = 4) -> str:
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            return urllib.request.urlopen(req, timeout=150).read().decode("utf-8", "ignore")
        except Exception as ex:  # noqa: BLE001
            if i == intentos - 1:
                raise
            print(f"    reintento {i + 1}: {ex}", file=sys.stderr)
            time.sleep(10 * (i + 1))
    return ""


def filas(h: str) -> list[list[str]]:
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(c) >= 8 and iso(c[2]):
            out.append(c)
    return out


def bajar_mes(a: int, m: int, tipo: int) -> list[list[str]]:
    todas, p = [], 1
    while True:
        h = get(URL.format(a=a, m=m, t=tipo, p=p))
        fs = filas(h)
        todas += fs
        paginas = [int(x) for x in re.findall(r"[?&]pag=(\d+)", h)]
        if not fs or p >= max(paginas or [1]):
            break
        p += 1
        time.sleep(1)
    return todas


def mes_cacheado(a: int, m: int, refrescar: bool) -> dict | None:
    os.makedirs(CACHE, exist_ok=True)
    f = os.path.join(CACHE, f"{a}-{m:02d}.json")
    if os.path.exists(f) and not refrescar:
        return json.load(open(f, encoding="utf-8"))
    try:
        todos = bajar_mes(a, m, 0)
        inter = bajar_mes(a, m, 2) if todos else []
    except Exception as ex:  # noqa: BLE001
        print(f"  [!] {a}-{m:02d}: {ex}", file=sys.stderr)
        return json.load(open(f, encoding="utf-8")) if os.path.exists(f) else None
    if not todos:
        return None
    d = {"todos": todos, "internacionales": inter}
    json.dump(d, open(f, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"  {a}-{m:02d}: {len(todos)} viajes ({len(inter)} internacionales)", file=sys.stderr)
    return d


class Padron:
    """Reconoce a un congresista 2026–2031 en el texto de 'usuario' o 'área/oficina'."""

    def __init__(self, congresistas: list[dict]):
        self.ms = []
        for c in congresistas:
            ap, _, nom = c["nombre"].partition(",")
            aps, noms = plano(ap).split(), plano(nom).split()
            if not aps:
                continue
            self.ms.append({"c": c, "aps": aps, "pila": noms[0] if noms else "", "noms": noms})

    @staticmethod
    def _tiene(t: str, palabra: str) -> bool:
        return re.search(rf"(?<![A-Z]){re.escape(palabra)}", t) is not None

    def buscar(self, texto: str, exigir_nombre: bool) -> dict | None:
        t = plano(texto)
        cands = []
        for x in self.ms:
            aps = x["aps"][:2] if len(x["aps"]) >= 2 else x["aps"]
            if not all(self._tiene(t, a) for a in aps):
                continue
            nombre_ok = any(self._tiene(t, n[:5]) for n in x["noms"] if len(n) >= 3)
            if exigir_nombre and not nombre_ok:
                continue
            cands.append((nombre_ok, x))
        if not cands:
            return None
        con_nombre = [x for ok, x in cands if ok]
        elegidos = con_nombre or [x for _, x in cands]
        return elegidos[0]["c"] if len(elegidos) == 1 else None


def ruta_legible(r: str) -> str:
    partes = [p.strip() for p in re.split(r"\s*-\s*", r or "") if p.strip()]
    return " – ".join(IATA.get(p.upper(), p.title() if p.isupper() else p) for p in partes)


def persona(usuario: str) -> str:
    return " ".join(plano(usuario.replace("/", " ")).split()[:2])


def agrupar(filas_: list[dict]) -> list[dict]:
    """Une el pasaje y los viáticos de un mismo viaje (el PTE los registra en filas separadas,
    a veces con fechas corridas un día) en un solo viaje por persona y fechas que se solapan."""
    from datetime import date as _d, timedelta
    out = []
    porp = defaultdict(list)
    for v in filas_:
        porp[persona(v["usuario"])].append(v)
    for _, vs in porp.items():
        vs.sort(key=lambda v: v["salida"] or "")
        g = None
        for v in vs:
            ini = v["salida"] or ""
            fin = v["retorno"] or ini
            if g and ini and ini <= (_d.fromisoformat(g["retorno"]) + timedelta(days=1)).isoformat():
                g["retorno"] = max(g["retorno"], fin)
                for k in ("pasaje", "viaticos", "total"):
                    g[k] = round(g[k] + v[k], 2)
                g["internacional"] = g["internacional"] or v["internacional"]
                if " – " in v["ruta"] and len(v["ruta"].split(" – ")) > len(g["ruta"].split(" – ")):
                    g["ruta"] = v["ruta"]
                if len(v["usuario"]) > len(g["usuario"]):
                    g["usuario"] = v["usuario"]
                continue
            g = {**v, "retorno": fin}
            out.append(g)
    return sorted(out, key=lambda v: v["salida"] or "", reverse=True)


def main() -> int:
    bic = json.load(open(BIC, encoding="utf-8"))
    padron = Padron(bic["congresistas"])
    hoy = date.today()
    meses = []
    a, m = DESDE
    while (a, m) <= (hoy.year, hoy.month):
        meses.append((a, m))
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    datos = {}
    for i, (a, m) in enumerate(meses):
        d = mes_cacheado(a, m, refrescar=i >= len(meses) - RECIENTES)
        if d:
            datos[f"{a}-{m:02d}"] = d
    if not datos:
        print("[!] el PTE no devolvió viajes; se conserva viajes.json", file=sys.stderr)
        return 0

    por = defaultdict(lambda: {"propios": [], "despacho": []})
    por_mes = defaultdict(lambda: {"registros": 0, "monto": 0.0, "internacionales": 0, "monto_internacional": 0.0})
    por_area = defaultdict(lambda: {"registros": 0, "monto": 0.0})
    internacionales = []
    vistos = set()
    for mes, d in sorted(datos.items()):
        inter_keys = {(r[1], r[2], r[4]) for r in d.get("internacionales", [])}
        for r in d["todos"]:
            area, usuario, sal, ret, ruta, pas, via, tot = r[:8]
            fs = iso(sal)
            k = (usuario, sal, ret, ruta, tot)
            if k in vistos:
                continue
            vistos.add(k)
            es_int = (usuario, sal, ruta) in inter_keys
            v = {"salida": fs, "retorno": iso(ret), "ruta": ruta_legible(ruta), "usuario": usuario.title(),
                 "area": area, "pasaje": monto(pas), "viaticos": monto(via), "total": monto(tot),
                 "internacional": es_int, "autoriza": r[9] if len(r) > 9 else ""}
            por_mes[mes]["registros"] += 1
            por_mes[mes]["monto"] += v["total"]
            if es_int:
                por_mes[mes]["internacionales"] += 1
                por_mes[mes]["monto_internacional"] += v["total"]
            if fs and fs < INSTALACION:
                continue
            area_norm = re.sub(r"\s+", " ", area.strip().upper())[:80]
            por_area[area_norm]["registros"] += 1
            por_area[area_norm]["monto"] += v["total"]
            propio = padron.buscar(usuario, exigir_nombre=True)
            if propio:
                por[(propio["camara"], propio["nombre"])]["propios"].append(v)
            else:
                desp = padron.buscar(area, exigir_nombre=False)
                if desp:
                    por[(desp["camara"], desp["nombre"])]["despacho"].append(v)
            if es_int and v["total"] > 0:
                internacionales.append({**v, "congresista": propio["nombre"] if propio else None})

    def resumen(vs):
        return {"viajes": len(vs), "pasajes": round(sum(x["pasaje"] for x in vs), 2),
                "viaticos": round(sum(x["viaticos"] for x in vs), 2), "total": round(sum(x["total"] for x in vs), 2),
                "internacionales": sum(1 for x in vs if x["internacional"])}

    salida = []
    for c in bic["congresistas"]:
        x = por.get((c["camara"], c["nombre"]))
        if x:
            x = {"propios": agrupar(x["propios"]), "despacho": agrupar(x["despacho"])}
        if not x:
            salida.append({"camara": c["camara"], "nombre": c["nombre"], "propios": resumen([]), "despacho": resumen([]), "detalle": []})
            continue
        destinos = defaultdict(int)
        for v in x["propios"]:
            for p in v["ruta"].split(" – "):
                if p and p != "Lima":
                    destinos[p] += 1
        det = sorted([{**v, "tipo": "propio"} for v in x["propios"]] + [{**v, "tipo": "despacho"} for v in x["despacho"]],
                     key=lambda v: v["salida"] or "", reverse=True)
        salida.append({"camara": c["camara"], "nombre": c["nombre"], "propios": resumen(x["propios"]),
                       "despacho": resumen(x["despacho"]), "destinos": sorted(destinos.items(), key=lambda d: -d[1])[:5],
                       "viajeros_despacho": len({persona(v["usuario"]) for v in x["despacho"]}),
                       "detalle": [{k: v for k, v in x.items() if k != "autoriza"} for x in det[:30]]})

    doc = {
        "meta": {"generado": hoy.isoformat(), "meses": sorted(datos), "desde": INSTALACION,
                 "fuente": "Portal de Transparencia Estándar — Congreso de la República: pasajes y viáticos",
                 "nota": "Viajes pagados por el Congreso. 'Propios': viajó el congresista. 'Despacho': el viaje lo pidió su "
                         "despacho para alguien de su equipo. El PTE publica con ~2 meses de rezago; los viajes por comisiones, "
                         "Mesa Directiva o Parlamento Andino van en los totales generales."},
        "por_mes": {k: {**v, "monto": round(v["monto"], 2), "monto_internacional": round(v["monto_internacional"], 2)}
                    for k, v in sorted(por_mes.items())},
        "top_areas": sorted(({"area": k, **{**v, "monto": round(v["monto"], 2)}} for k, v in por_area.items()),
                            key=lambda x: -x["monto"])[:25],
        "internacionales": sorted(internacionales, key=lambda v: v["salida"] or "", reverse=True),
        "congresistas": salida,
    }
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    con = sum(1 for s in salida if s["propios"]["viajes"] or s["despacho"]["viajes"])
    tot = sum(s["propios"]["total"] + s["despacho"]["total"] for s in salida)
    print(f"[ok] {OUT}: meses {', '.join(sorted(datos))} · {con}/{len(salida)} congresistas con viajes · "
          f"S/ {tot:,.0f} atribuidos · {len(internacionales)} internacionales", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
