"""
Convierte el Excel de plantilla (formato "PLANTILLA TIENDAS") al JSON que
acepta POST /api/admin/importar.

Uso:  python excel_a_json.py "plantilla.xls" salida.json

Formato esperado del Excel (una sola hoja):
  - Fila de tienda:   columna C = codigo (ej. 0136), columna D = nombre
  - Fila de empleado: columna C = numero (ej. 0009V0136), F = nombre,
                      G = fecha de ingreso, H = puesto
  Cada empleado pertenece a la ultima tienda que aparece arriba de el.

IMPORTANTE: el JSON generado contiene datos personales. No lo subas a GitHub.
"""

import json
import sys
from collections import Counter

import pandas as pd


def convertir(ruta_excel):
    df = pd.read_excel(ruta_excel, header=None, dtype={2: str})
    tiendas, empleados, actual = [], [], None
    for _, r in df.iterrows():
        codigo, nombre_tienda, nombre_emp = r[2], r[3], r[5]
        if pd.notna(codigo) and pd.notna(nombre_tienda):
            actual = {"codigo": str(codigo).strip().zfill(4), "nombre": str(nombre_tienda).strip()}
            tiendas.append(actual)
        elif pd.notna(codigo) and pd.notna(nombre_emp) and actual:
            ingreso = r[6]
            empleados.append({
                "numero_empleado": str(codigo).strip(),
                "nombre_completo": " ".join(str(nombre_emp).split()),
                "puesto": str(r[7]).strip() if pd.notna(r[7]) else None,
                "tienda_codigo": actual["codigo"],
                "fecha_ingreso": ingreso.strftime("%Y-%m-%d") if pd.notna(ingreso) else None,
            })
    return {"tiendas": tiendas, "empleados": empleados}


if __name__ == "__main__":
    datos = convertir(sys.argv[1])
    repetidos = [n for n, c in Counter(e["numero_empleado"] for e in datos["empleados"]).items() if c > 1]
    print(f"Tiendas: {len(datos['tiendas'])}  Empleados: {len(datos['empleados'])}")
    if repetidos:
        print("ATENCION, numeros de empleado repetidos:", ", ".join(repetidos))
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
