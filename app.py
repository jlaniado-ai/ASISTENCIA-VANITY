"""
Servidor de Asistencia Vanity - Version Render (PostgreSQL)

Variables de entorno (se configuran en Render -> Environment):
  DATABASE_URL     URL interna de la base PostgreSQL de Render (obligatoria)
  TOKEN_TIENDA     Clave que usan las PCs de tienda para enviar marcajes
  ADMIN_PASSWORD   Contrasena para ver reportes y administrar (usuario: admin)
  ZONA_HORARIA     Opcional. Por defecto America/Mexico_City
"""

import os
import hmac
from datetime import datetime, timedelta, date, time
from decimal import Decimal
from functools import wraps
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from flask import Flask, request, jsonify, Response
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

ORIGEN_CONFIG = {}  # de donde salio cada variable (nunca su valor)


def _config(nombre):
    """Lee una variable de configuracion de forma tolerante.

    1. Variable de entorno exacta.
    2. Variable con el nombre mal escrito (espacios o minusculas).
    3. "Secret File" de Render (/etc/secrets/NOMBRE o ./NOMBRE).
    """
    valor = os.environ.get(nombre, "").strip().strip('"').strip("'")
    if valor:
        ORIGEN_CONFIG[nombre] = "variable"
        return valor
    for clave, v in os.environ.items():
        if clave != nombre and clave.strip().upper() == nombre and v.strip():
            ORIGEN_CONFIG[nombre] = "variable con nombre mal escrito: %r" % clave
            return v.strip().strip('"').strip("'")
    for ruta in ("/etc/secrets/" + nombre, nombre):
        try:
            with open(ruta, encoding="utf-8") as f:
                valor = f.read().strip().strip('"').strip("'")
            if valor:
                ORIGEN_CONFIG[nombre] = "archivo secreto " + ruta
                return valor
        except OSError:
            pass
    ORIGEN_CONFIG[nombre] = "falta" if nombre not in os.environ else "existe pero vacia"
    return ""


DATABASE_URL = _config("DATABASE_URL")
TOKEN_TIENDA = _config("TOKEN_TIENDA")
ADMIN_PASSWORD = _config("ADMIN_PASSWORD")
ZONA = ZoneInfo(os.environ.get("ZONA_HORARIA", "America/Mexico_City"))

TIPOS_MARCAJE = ("entrada", "salida", "salida_comida", "regreso_comida")


def ahora():
    """Hora actual de Mexico, sin zona (asi se guarda en la base)."""
    return datetime.now(ZONA).replace(tzinfo=None, microsecond=0)


def get_db():
    if not DATABASE_URL:
        raise RuntimeError("Falta la variable DATABASE_URL")
    # prepare_threshold=None: compatible con el pooler de Neon (PgBouncer)
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None)


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tiendas (
                id SERIAL PRIMARY KEY,
                codigo TEXT UNIQUE NOT NULL,
                nombre TEXT NOT NULL,
                hora_entrada TIME NOT NULL DEFAULT '10:00',
                tolerancia_minutos INTEGER NOT NULL DEFAULT 15
            );

            CREATE TABLE IF NOT EXISTS empleados (
                id SERIAL PRIMARY KEY,
                numero_empleado TEXT UNIQUE NOT NULL,
                nombre_completo TEXT NOT NULL,
                puesto TEXT,
                tienda_id INTEGER REFERENCES tiendas(id),
                fecha_ingreso DATE,
                saldo_vacaciones NUMERIC(5,1) NOT NULL DEFAULT 12.0,
                activo BOOLEAN NOT NULL DEFAULT TRUE
            );

            CREATE TABLE IF NOT EXISTS marcajes (
                id SERIAL PRIMARY KEY,
                empleado_id INTEGER NOT NULL REFERENCES empleados(id),
                fecha_hora TIMESTAMP NOT NULL,
                tipo TEXT NOT NULL DEFAULT 'entrada',
                tienda_id INTEGER REFERENCES tiendas(id),
                tienda_nombre TEXT,
                es_retardo BOOLEAN NOT NULL DEFAULT FALSE,
                minutos_retardo INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS marcajes_fecha_idx ON marcajes (fecha_hora);

            CREATE TABLE IF NOT EXISTS vacaciones (
                id SERIAL PRIMARY KEY,
                empleado_id INTEGER NOT NULL REFERENCES empleados(id),
                fecha_inicio DATE NOT NULL,
                fecha_fin DATE NOT NULL,
                dias NUMERIC(5,1),
                notas TEXT
            );
        """)


if DATABASE_URL:
    init_db()


# ============================================================
# SEGURIDAD
# ============================================================

def _igual(a, b):
    return bool(a) and bool(b) and hmac.compare_digest(str(a), str(b))


def requiere_tienda(f):
    """Para las PCs de tienda: encabezado  X-Token: <TOKEN_TIENDA>."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not TOKEN_TIENDA:
            return jsonify({"ok": False, "error": "Servidor sin TOKEN_TIENDA configurado"}), 503
        if not _igual(request.headers.get("X-Token"), TOKEN_TIENDA):
            return jsonify({"ok": False, "error": "Token invalido"}), 401
        return f(*args, **kwargs)
    return wrapper


def requiere_admin(f):
    """Para reportes y administracion: usuario 'admin' + ADMIN_PASSWORD."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not ADMIN_PASSWORD:
            return jsonify({"ok": False, "error": "Servidor sin ADMIN_PASSWORD configurado"}), 503
        auth = request.authorization
        if not auth or auth.username != "admin" or not _igual(auth.password, ADMIN_PASSWORD):
            return Response("Acceso restringido", 401,
                            {"WWW-Authenticate": 'Basic realm="Asistencia Vanity"'})
        return f(*args, **kwargs)
    return wrapper


# ============================================================
# AUXILIARES
# ============================================================

def buscar_tienda(cur, texto):
    """Busca una tienda por codigo (ej. 0136 o 136) o por nombre (ej. CELAYA 1)."""
    if not texto:
        return None
    texto = str(texto).strip()
    cur.execute("""
        SELECT * FROM tiendas
        WHERE codigo = lpad(%s, 4, '0') OR upper(nombre) = upper(%s)
        LIMIT 1
    """, (texto, texto))
    return cur.fetchone()


def calcular_retardo(momento, tienda):
    """Es retardo si llega despues de hora_entrada + tolerancia.
    Los minutos de retardo se cuentan desde la hora de entrada."""
    if not tienda:
        return False, 0
    entrada = datetime.combine(momento.date(), tienda["hora_entrada"])
    limite = entrada + timedelta(minutes=tienda["tolerancia_minutos"])
    if momento > limite:
        return True, int((momento - entrada).total_seconds() // 60)
    return False, 0


def fecha_param():
    """Lee ?fecha=AAAA-MM-DD o usa hoy (hora de Mexico)."""
    valor = request.args.get("fecha")
    return date.fromisoformat(valor) if valor else ahora().date()


def serializar(filas):
    salida = []
    for fila in filas:
        d = {}
        for k, v in fila.items():
            if isinstance(v, (datetime, date)):
                d[k] = v.isoformat()
            elif isinstance(v, time):
                d[k] = v.strftime("%H:%M")
            elif isinstance(v, Decimal):
                d[k] = float(v)
            else:
                d[k] = v
        salida.append(d)
    return salida


# ============================================================
# ENDPOINTS PUBLICOS
# ============================================================

@app.route("/")
def home():
    return """
    <html><head><title>Asistencia Vanity</title>
    <style>body{font-family:Arial,sans-serif;max-width:700px;margin:40px auto;padding:20px}</style>
    </head><body>
      <h1>Asistencia Vanity</h1>
      <p style="color:green">&#10003; Servidor funcionando</p>
      <p>Los reportes requieren usuario y contrasena.</p>
    </body></html>
    """


@app.route("/api/health")
def health():
    estado = {"status": "ok", "hora_mexico": ahora().isoformat()}
    try:
        with get_db() as conn:
            conn.execute("SELECT 1")
        estado["base_de_datos"] = "ok"
    except Exception as e:  # noqa: BLE001
        estado["base_de_datos"] = "error: " + e.__class__.__name__
    # Diagnostico sin valores secretos
    estado["configuracion"] = ORIGEN_CONFIG
    estado["servicio"] = os.environ.get("RENDER_SERVICE_NAME", "desconocido")
    estado["commit"] = os.environ.get("RENDER_GIT_COMMIT", "")[:7] or "desconocido"
    return jsonify(estado)


# ============================================================
# ENDPOINTS PARA LAS PCs DE TIENDA
# ============================================================

@app.route("/api/marcaje", methods=["POST"])
@requiere_tienda
def registrar_marcaje():
    data = request.get_json(silent=True) or {}
    numero = str(data.get("numero_empleado") or "").strip()
    tipo = data.get("tipo", "entrada")
    tienda_texto = data.get("tienda", "")

    if not numero:
        return jsonify({"ok": False, "error": "Falta numero_empleado"}), 400
    if tipo not in TIPOS_MARCAJE:
        return jsonify({"ok": False, "error": "Tipo de marcaje invalido"}), 400

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, nombre_completo, tienda_id FROM empleados
            WHERE numero_empleado = %s AND activo
        """, (numero,))
        emp = cur.fetchone()
        if not emp:
            return jsonify({"ok": False, "error": "Empleado no encontrado"}), 404

        # Horario de la tienda donde marca; si no se reconoce, el de su tienda asignada.
        tienda = buscar_tienda(cur, tienda_texto)
        if not tienda and emp["tienda_id"]:
            cur.execute("SELECT * FROM tiendas WHERE id = %s", (emp["tienda_id"],))
            tienda = cur.fetchone()

        momento = ahora()
        es_retardo, minutos = False, 0
        if tipo == "entrada":
            es_retardo, minutos = calcular_retardo(momento, tienda)

        cur.execute("""
            INSERT INTO marcajes (empleado_id, fecha_hora, tipo, tienda_id, tienda_nombre,
                                  es_retardo, minutos_retardo)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (emp["id"], momento, tipo, tienda["id"] if tienda else None,
              tienda["nombre"] if tienda else tienda_texto, es_retardo, minutos))

    return jsonify({
        "ok": True,
        "nombre": emp["nombre_completo"],
        "tipo": tipo,
        "tienda": tienda["nombre"] if tienda else None,
        "es_retardo": es_retardo,
        "minutos_retardo": minutos,
        "fecha_hora": momento.isoformat(),
    })


# ============================================================
# REPORTES (requieren admin)
# ============================================================

@app.route("/api/reporte/hoy")
@requiere_admin
def reporte_hoy():
    dia = fecha_param()
    with get_db() as conn:
        filas = conn.execute("""
            SELECT e.numero_empleado, e.nombre_completo, m.fecha_hora, m.tipo,
                   m.es_retardo, m.minutos_retardo, m.tienda_nombre
            FROM marcajes m JOIN empleados e ON e.id = m.empleado_id
            WHERE m.fecha_hora::date = %s
            ORDER BY m.fecha_hora DESC
        """, (dia,)).fetchall()
    return jsonify({"fecha": dia.isoformat(), "marcajes": serializar(filas)})


@app.route("/api/faltas/hoy")
@requiere_admin
def faltas_hoy():
    dia = fecha_param()
    with get_db() as conn:
        filas = conn.execute("""
            SELECT e.numero_empleado, e.nombre_completo, t.nombre AS tienda
            FROM empleados e LEFT JOIN tiendas t ON t.id = e.tienda_id
            WHERE e.activo
              AND NOT EXISTS (SELECT 1 FROM marcajes m
                              WHERE m.empleado_id = e.id AND m.tipo = 'entrada'
                                AND m.fecha_hora::date = %s)
              AND NOT EXISTS (SELECT 1 FROM vacaciones v
                              WHERE v.empleado_id = e.id
                                AND %s BETWEEN v.fecha_inicio AND v.fecha_fin)
            ORDER BY t.nombre, e.nombre_completo
        """, (dia, dia)).fetchall()
    return jsonify({"fecha": dia.isoformat(), "faltas": serializar(filas)})


@app.route("/api/empleados")
@requiere_admin
def listar_empleados():
    with get_db() as conn:
        filas = conn.execute("""
            SELECT e.numero_empleado, e.nombre_completo, e.puesto, t.nombre AS tienda,
                   e.fecha_ingreso, e.saldo_vacaciones
            FROM empleados e LEFT JOIN tiendas t ON t.id = e.tienda_id
            WHERE e.activo ORDER BY t.nombre, e.nombre_completo
        """).fetchall()
    return jsonify(serializar(filas))


@app.route("/api/tiendas")
@requiere_admin
def listar_tiendas():
    with get_db() as conn:
        filas = conn.execute("""
            SELECT t.codigo, t.nombre, t.hora_entrada, t.tolerancia_minutos,
                   count(e.id) FILTER (WHERE e.activo) AS empleados
            FROM tiendas t LEFT JOIN empleados e ON e.tienda_id = t.id
            GROUP BY t.id ORDER BY t.nombre
        """).fetchall()
    return jsonify(serializar(filas))


# ============================================================
# ADMINISTRACION (requiere admin)
# ============================================================

@app.route("/api/admin/importar", methods=["POST"])
@requiere_admin
def importar_plantilla():
    """Carga o actualiza tiendas y empleados.
    JSON: {"tiendas": [{codigo, nombre, hora_entrada?, tolerancia_minutos?}],
           "empleados": [{numero_empleado, nombre_completo, puesto, tienda_codigo, fecha_ingreso}]}
    Si un empleado ya existe (mismo numero), se actualizan sus datos."""
    data = request.get_json(silent=True) or {}
    with get_db() as conn:
        cur = conn.cursor()
        for t in data.get("tiendas", []):
            hora, tol = t.get("hora_entrada"), t.get("tolerancia_minutos")
            cur.execute("""
                INSERT INTO tiendas (codigo, nombre, hora_entrada, tolerancia_minutos)
                VALUES (lpad(%s, 4, '0'), %s, COALESCE(%s::time, '10:00'), COALESCE(%s::int, 15))
                ON CONFLICT (codigo) DO UPDATE SET
                    nombre = EXCLUDED.nombre,
                    hora_entrada = COALESCE(%s::time, tiendas.hora_entrada),
                    tolerancia_minutos = COALESCE(%s::int, tiendas.tolerancia_minutos)
            """, (str(t["codigo"]), t["nombre"], hora, tol, hora, tol))
        sin_tienda = []
        for e in data.get("empleados", []):
            tienda = buscar_tienda(cur, e.get("tienda_codigo"))
            if not tienda:
                sin_tienda.append(e["numero_empleado"])
            cur.execute("""
                INSERT INTO empleados (numero_empleado, nombre_completo, puesto, tienda_id, fecha_ingreso)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (numero_empleado) DO UPDATE SET
                    nombre_completo = EXCLUDED.nombre_completo,
                    puesto = EXCLUDED.puesto,
                    tienda_id = EXCLUDED.tienda_id,
                    fecha_ingreso = EXCLUDED.fecha_ingreso,
                    activo = TRUE
            """, (e["numero_empleado"], e["nombre_completo"], e.get("puesto"),
                  tienda["id"] if tienda else None, e.get("fecha_ingreso")))
        total_t = cur.execute("SELECT count(*) AS n FROM tiendas").fetchone()["n"]
        total_e = cur.execute("SELECT count(*) AS n FROM empleados WHERE activo").fetchone()["n"]
    return jsonify({"ok": True, "tiendas_en_base": total_t, "empleados_activos": total_e,
                    "empleados_sin_tienda": sin_tienda})


@app.route("/api/admin/tienda/<codigo>", methods=["PUT"])
@requiere_admin
def actualizar_horario(codigo):
    """Cambia el horario de una tienda. JSON: {"hora_entrada": "10:00", "tolerancia_minutos": 10}"""
    data = request.get_json(silent=True) or {}
    with get_db() as conn:
        cur = conn.cursor()
        tienda = buscar_tienda(cur, codigo)
        if not tienda:
            return jsonify({"ok": False, "error": "Tienda no encontrada"}), 404
        cur.execute("""
            UPDATE tiendas SET hora_entrada = COALESCE(%s::time, hora_entrada),
                               tolerancia_minutos = COALESCE(%s::int, tolerancia_minutos)
            WHERE id = %s
        """, (data.get("hora_entrada"), data.get("tolerancia_minutos"), tienda["id"]))
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
