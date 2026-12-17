"""
Actualiza data/reference/IPC.xlsx con los meses nuevos del IPC INDEC.

Uso:
    python scripts/actualizar_ipc.py                      # solo Nivel General (API)
    python scripts/actualizar_ipc.py --divisiones RUTA    # + completa divisiones desde
                                                          #   un IPC.xlsx del mismo formato

- Nivel General: API de Series de Tiempo de datos.gob.ar, serie 148.3_INIVELNAL_DICI_M_26
  (IPC nacional, dic-2016=100). Es la unica columna que usan los notebooks.
- Antes de agregar, compara la API contra los meses que ya estan en el archivo y
  aborta si difieren mas de 0,5 puntos de indice (cambio de base o de serie).
- Respaldo INDEC: la API suele publicar el mes nuevo dias despues que el INDEC. Los meses que
  la API todavia no tiene se toman de serie_ipc_divisiones.csv (INDEC, region Nacional), con el
  mismo control de tolerancia. De ese CSV se completan ademas las divisiones vacias (COICOP 01-12).
- Divisiones (opcional): se completan solo las celdas vacias, desde el archivo indicado.
"""

import argparse
import io
from pathlib import Path

import openpyxl
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
IPC_FILE = ROOT / "data" / "reference" / "IPC.xlsx"
API = "https://apis.datos.gob.ar/series/api/series/"
SERIE = "148.3_INIVELNAL_DICI_M_26"
TOLERANCIA = 0.5
INDEC_CSV = "https://www.indec.gob.ar/ftp/cuadros/economia/serie_ipc_divisiones.csv"


def serie_api() -> pd.Series:
    r = requests.get(API, params={"ids": SERIE, "format": "csv",
                                  "start_date": "2017-01-01", "limit": 5000}, timeout=60)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text), parse_dates=["indice_tiempo"])
    return df.set_index("indice_tiempo").iloc[:, 0]


def tabla_indec() -> pd.DataFrame:
    """IPC Nacional del INDEC: filas = mes, columnas = codigo ('0' nivel general, '01'..'12')."""
    r = requests.get(INDEC_CSV, timeout=120)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.content.decode("latin-1")), sep=";", decimal=",",
                     dtype={"Codigo": str, "Periodo": str})
    df = df[(df["Region"] == "Nacional") & (df["Clasificador"].str.startswith("Nivel general"))]
    df["fecha"] = pd.to_datetime(df["Periodo"], format="%Y%m")
    return df.pivot_table(index="fecha", columns="Codigo", values="Indice_IPC", aggfunc="first")


def controlar(existentes: dict, serie: pd.Series, nombre: str):
    comunes = [d for d in existentes if d in serie.index]
    dif = max(abs(existentes[d] - serie[d]) for d in comunes)
    print(f"Meses comunes archivo/{nombre}: {len(comunes)} | dif. maxima: {dif:.4f}")
    if dif > TOLERANCIA:
        raise SystemExit(f"{nombre} no coincide con el archivo (posible cambio de base). Revisar a mano.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--divisiones", help="IPC.xlsx con divisiones para completar celdas vacias")
    ap.add_argument("--sin-indec", action="store_true", help="no usar el respaldo del CSV del INDEC")
    args = ap.parse_args()

    api = serie_api()
    wb = openpyxl.load_workbook(IPC_FILE)
    ws = wb.active
    hdr = [c.value for c in ws[1]]

    existentes = {pd.Timestamp(r[0].value): r[1].value
                  for r in ws.iter_rows(min_row=2) if r[0].value is not None}
    controlar(existentes, api, "API")

    indec = None
    if not args.sin_indec:
        try:
            indec = tabla_indec()
            controlar(existentes, indec["0"].dropna(), "INDEC")
        except (requests.RequestException, KeyError, ValueError) as e:
            print(f"  (respaldo INDEC no disponible: {e})")
            indec = None

    ultimo = max(existentes)
    fmt = ws.cell(ws.max_row, 1).number_format
    serie = api
    if indec is not None:
        extra = indec["0"].dropna()
        serie = pd.concat([api, extra[extra.index > api.index.max()]])
    nuevos = serie[serie.index > ultimo]
    for d, v in nuevos.items():
        origen = "API" if d in api.index else "INDEC"
        ws.append([d.to_pydatetime(), float(v)])
        ws.cell(ws.max_row, 1).number_format = fmt
        print(f"  agregado {d:%Y-%m}: {v} ({origen})")
    if nuevos.empty:
        print(f"Sin meses nuevos (ultimo: {ultimo:%Y-%m}).")

    # Divisiones vacias desde el INDEC (columnas 2..13 = COICOP 01..12, en ese orden)
    n_indec = 0
    if indec is not None:
        for row in ws.iter_rows(min_row=2):
            d = pd.Timestamp(row[0].value)
            if d not in indec.index:
                continue
            for j in range(2, min(len(row), 14)):
                cod = f"{j - 1:02d}"
                if row[j].value is None and cod in indec.columns and pd.notna(indec.loc[d, cod]):
                    row[j].value = float(indec.loc[d, cod])
                    n_indec += 1
        print(f"Divisiones completadas desde INDEC: {n_indec} celdas")

    n = 0
    if args.divisiones:
        src = pd.read_excel(args.divisiones).set_index("date")
        for row in ws.iter_rows(min_row=2):
            d = pd.Timestamp(row[0].value)
            for j, c in enumerate(row[1:], 1):
                if c.value is None and d in src.index and hdr[j] in src.columns:
                    c.value = float(src.loc[d, hdr[j]])
                    n += 1
        print(f"Divisiones completadas: {n} celdas")

    cambios = len(nuevos) + n_indec + (n if args.divisiones else 0)
    if cambios:
        wb.save(IPC_FILE)
        print(f"Guardado: {IPC_FILE.relative_to(ROOT)}")
    else:
        print("Sin cambios: el archivo no se modifico.")


if __name__ == "__main__":
    main()
