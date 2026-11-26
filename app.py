"""
Servidor de Asistencia Vanity - Versión Render (SQLite)
Desplegable en el plan Free de Render.
"""

import os
import sqlite3
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, render_template_string
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# Base de datos SQLite (se guarda en el disco de Render)
DB_PATH = os.environ.get("DB_PATH", "asistencia.db")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tiendas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT UNIQUE NOT NULL,
            hora_apertura TEXT DEFAULT '10:00',
            tolerancia_minutos INTEGER DEFAULT 15
        );
        
        CREATE TABLE IF NOT EXISTS empleados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero_empleado TEXT UNIQUE,
            nombre_completo TEXT NOT NULL,
            puesto TEXT,
            tienda_id INTEGER,
            saldo_vacaciones REAL DEFAULT 12.0,
            activo INTEGER DEFAULT 1
        );
        
        CREATE TABLE IF NOT EXISTS marcajes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empleado_id INTEGER NOT NULL,
            fecha_hora TEXT NOT NULL,
            tipo TEXT DEFAULT 'entrada',
            tienda_nombre TEXT,
            es_retardo INTEGER DEFAULT 0,
            minutos_retardo INTEGER DEFAULT 0,
            FOREIGN KEY (empleado_id) REFERENCES empleados(id)
        );
        
        CREATE TABLE IF NOT EXISTS vacaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empleado_id INTEGER NOT NULL,
            fecha_inicio TEXT,
            fecha_fin TEXT,
            dias REAL,
            notas TEXT
        );
    """)
    conn.commit()
    conn.close()

# Inicializar al arrancar
init_db()

# ============================================================
# ENDPOINTS
# ============================================================

@app.route("/")
def home():
    return render_template_string("""
    <html>
    <head><title>Asistencia Vanity</title>
    <style>
        body { font-family: Arial, sans-serif; max-width: 800px; margin: 40px auto; padding: 20px; }
        h1 { color: #333; }
        .ok { color: green; }
        a { color: #0066cc; }
    </style>
    </head>
    <body>
        <h1>Asistencia Vanity</h1>
        <p class="ok">✓ Servidor funcionando</p>
        <p>Endpoints disponibles:</p>
        <ul>
            <li><a href="/api/reporte/hoy">/api/reporte/hoy</a> - Marcajes de hoy</li>
            <li><a href="/api/faltas/hoy">/api/faltas/hoy</a> - Faltas de hoy</li>
            <li><a href="/api/empleados">/api/empleados</a> - Lista de empleados</li>
        </ul>
        <p><small>Versión de prueba - SQLite</small></p>
    </body>
    </html>
    """)

@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "timestamp": datetime.now().isoformat()})

@app.route("/api/marcaje", methods=["POST"])
def registrar_marcaje():
    data = request.json or {}
    numero = data.get("numero_empleado")
    tipo = data.get("tipo", "entrada")
    tienda = data.get("tienda", "")
    
    if not numero:
        return jsonify({"ok": False, "error": "Falta numero_empleado"}), 400
    
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, nombre_completo FROM empleados WHERE numero_empleado = ? AND activo = 1", (numero,))
    emp = cur.fetchone()
    
    if not emp:
        conn.close()
        return jsonify({"ok": False, "error": "Empleado no encontrado"}), 404
    
    now = datetime.now()
    es_retardo, minutos = 0, 0
    
    # Cálculo simple de retardo (10:00 + 15 min)
    if tipo == "entrada":
        limite = now.replace(hour=10, minute=15, second=0, microsecond=0)
        if now > limite:
            es_retardo = 1
            minutos = int((now - limite).total_seconds() / 60)
    
    cur.execute("""
        INSERT INTO marcajes (empleado_id, fecha_hora, tipo, tienda_nombre, es_retardo, minutos_retardo)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (emp["id"], now.isoformat(), tipo, tienda, es_retardo, minutos))
    conn.commit()
    conn.close()
    
    return jsonify({
        "ok": True,
        "nombre": emp["nombre_completo"],
        "tipo": tipo,
        "es_retardo": bool(es_retardo),
        "minutos_retardo": minutos,
        "fecha_hora": now.isoformat()
    })

@app.route("/api/reporte/hoy")
def reporte_hoy():
    hoy = datetime.now().strftime("%Y-%m-%d")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT e.nombre_completo, e.numero_empleado, m.fecha_hora, m.tipo, 
               m.es_retardo, m.minutos_retardo, m.tienda_nombre
        FROM marcajes m
        JOIN empleados e ON m.empleado_id = e.id
        WHERE date(m.fecha_hora) = ?
        ORDER BY m.fecha_hora DESC
    """, (hoy,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify({"fecha": hoy, "marcajes": rows})

@app.route("/api/faltas/hoy")
def faltas_hoy():
    hoy = datetime.now().strftime("%Y-%m-%d")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT e.id, e.nombre_completo, e.numero_empleado
        FROM empleados e
        WHERE e.activo = 1
        AND e.id NOT IN (
            SELECT empleado_id FROM marcajes 
            WHERE date(fecha_hora) = ? AND tipo = 'entrada'
        )
    """, (hoy,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify({"fecha": hoy, "faltas": rows})

@app.route("/api/empleados")
def listar_empleados():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT numero_empleado, nombre_completo, puesto, saldo_vacaciones
        FROM empleados WHERE activo = 1 ORDER BY nombre_completo
    """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify(rows)

@app.route("/api/empleado", methods=["POST"])
def crear_empleado():
    """Endpoint para registrar empleados desde el cliente de tienda."""
    data = request.json or {}
    numero = data.get("numero_empleado")
    nombre = data.get("nombre_completo")
    puesto = data.get("puesto", "")
    
    if not numero or not nombre:
        return jsonify({"ok": False, "error": "Faltan datos"}), 400
    
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT OR IGNORE INTO empleados (numero_empleado, nombre_completo, puesto)
            VALUES (?, ?, ?)
        """, (numero, nombre, puesto))
        conn.commit()
        return jsonify({"ok": True, "mensaje": "Empleado registrado"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        conn.close()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
