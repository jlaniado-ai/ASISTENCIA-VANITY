# Guía: conectar el servidor a PostgreSQL (Neon, plan gratuito)

La base de datos vive en **Neon** (https://console.neon.tech), plan Free, sin caducidad.
El servidor sigue en Render.

## Paso 1. Crear la base de datos

1. Entra a https://console.neon.tech (puedes entrar con GitHub o Google).
2. Crea un proyecto (región sugerida: *AWS US East 2 (Ohio)*).

## Paso 2. Copiar la dirección de la base

1. En el proyecto, clic en **Connect** ("Connect to branch").
2. Clic en **Copy snippet**. Es una dirección que empieza con `postgresql://...`
   y contiene la contraseña: no la compartas.

## Paso 3. Poner las variables en el servidor

1. En el panel de Render, abre tu servicio web **asistencia-vanity**.
2. En el menú de la izquierda entra a **Environment**.
3. Clic en **+ Add Environment Variable** y agrega estas tres:

| Key | Value |
|---|---|
| `DATABASE_URL` | La dirección que copiaste en el paso 2 |
| `TOKEN_TIENDA` | El valor de `TOKEN_TIENDA` en el archivo `CLAVES_NO_COMPARTIR.txt` |
| `ADMIN_PASSWORD` | El valor de `ADMIN_PASSWORD` en el mismo archivo |

4. Clic en **Save Changes**.

## Paso 4. Subir el código nuevo

Lo hace Claude con tu autorización (`git push`). Render detecta el cambio y se actualiza solo en unos 2 o 3 minutos.

## Paso 5. Comprobar

Abre https://asistencia-vanity-1.onrender.com/api/health. Debe decir:

```
"base_de_datos": "ok",
"hora_mexico": "<la hora de México de ahora>"
```

## Ver reportes

Al abrir, por ejemplo, https://asistencia-vanity-1.onrender.com/api/faltas/hoy, el navegador pide usuario y contraseña:

- **Usuario:** `admin`
- **Contraseña:** el `ADMIN_PASSWORD`

Para ver otro día agrega `?fecha=2026-11-25` al final de la dirección.

## Enviar un marcaje desde una tienda (prueba)

```bash
curl -X POST https://asistencia-vanity-1.onrender.com/api/marcaje \
  -H "Content-Type: application/json" \
  -H "X-Token: <TOKEN_TIENDA>" \
  -d '{"numero_empleado": "0009V0136", "tienda": "CELAYA 1", "tipo": "entrada"}'
```

`tipo` puede ser `entrada`, `salida`, `salida_comida` o `regreso_comida`.
