# QTrace: demo de trazabilidad de calidad (OL31)

Aplicación web pequeña que muestra **una cadena de trazabilidad de calidad completa** en una obra ferroviaria tipo OL31:

```
Requisito → ITP con hold points → inspección en obra (móvil + foto) → NCR automática
         → contención → disposición (ingeniería) → acción correctiva → verificación
         → panel de indicadores → expediente de entrega (relationshandling)
```

Incluye la comprobación automática de **datos de máquina de columnas de cal-cemento**: se importa el CSV de la máquina y las columnas fuera de tolerancia abren una NCR al momento.

> **Todos los datos son ficticios.** Códigos de elemento, planos, valores de permiso y personas (salvo el Quality Officer) son inventados. La app no usa marcas ni logotipos de HOCHTIEF ni de Trafikverket. Mantenlo así.

## Stack

- **Backend:** FastAPI + SQLite (librería estándar `sqlite3`, sin ORM). Un único archivo de base de datos.
- **Frontend:** HTML + CSS + JavaScript sin compilación, servido por el propio FastAPI.
- **Despliegue:** Docker + Caddy (HTTPS automático), con alternativas nginx y systemd.
- API documentada automáticamente en `/api/docs` (útil para enseñar que hay un backend real).

```
app/
  main.py        API, reglas de negocio (hold points, flujo NCR por roles), expediente HTML
  db.py          esquema SQLite + datos de ejemplo (fechas relativas a hoy)
  static/        index.html, app.js, styles.css
sample_data/
  kc_rig_export.csv   export de máquina con 30 columnas (3 fuera de tolerancia)
deploy/          Caddyfile, nginx.conf, qtrace.service
```

## Ejecutar en local (2 minutos)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
RESET_ON_START=1 uvicorn app.main:app --reload
# abre http://127.0.0.1:8000
```

## Desplegar en tu servidor (demo.technesoluciones.es)

1. **DNS:** crea un registro `A` de `demo.technesoluciones.es` apuntando a la IP pública del servidor.
2. **Copia el proyecto** al servidor (`scp -r ol31-qms-demo usuario@servidor:/opt/`).
3. **Arranca el contenedor:**
   ```bash
   cd /opt/ol31-qms-demo
   docker compose up -d --build
   curl -s http://127.0.0.1:8010/api/meta   # debe devolver JSON
   ```
4. **HTTPS con Caddy:** añade el bloque de `deploy/Caddyfile` a tu `/etc/caddy/Caddyfile` y ejecuta `sudo systemctl reload caddy`.
   Con nginx: usa `deploy/nginx.conf` y luego `sudo certbot --nginx -d demo.technesoluciones.es`.
5. **Prueba desde el móvil con datos móviles**, no desde la wifi de casa, para confirmar que se ve desde fuera.

Para actualizar: `git pull` o copia los archivos de nuevo y ejecuta `docker compose up -d --build`.

### Variables de entorno

| Variable | Por defecto | Para qué |
|---|---|---|
| `RESET_ON_START` | `1` en compose | Cada reinicio vuelve a los datos de ejemplo |
| `DEMO_RESET_TOKEN` | vacío | Si lo rellenas, el reset solo funciona enviando la cabecera `X-Reset-Token` (el botón de la web deja de funcionar). Úsalo si dejas la demo pública mucho tiempo |
| `QMS_DB` | `data/qms.sqlite` | Ruta de la base de datos |
| `QMS_UPLOADS` | `data/uploads` | Carpeta de fotos de inspección |

**Antes de cada presentación:** pulsa *Reset demo data* (abajo a la derecha, dos clics) o ejecuta `docker compose restart`. Las fechas de ejemplo se recalculan respecto al día actual, así que el panel siempre parece «vivo».

## Reglas que la demo hace cumplir (lo que conviene enseñar)

- **Hold points:** un punto de espera no superado bloquea todas las actividades posteriores del ITP. El servidor lo impide aunque se llame a la API directamente.
- **Inspección fallida = NCR automática**, enlazada al elemento, a la actividad del ITP y al requisito de origen. Las notas son obligatorias porque pasan a ser la descripción.
- **Reinspección bloqueada** hasta que ingeniería apruebe una disposición.
- **Flujo NCR por roles:** contención (inspector o calidad) → disposición (**solo ingeniería**) → corrección, causa raíz y acción correctiva (calidad) → verificación de eficacia y cierre (calidad).
- **Datos de máquina:** profundidad ≥ diseño − 0,20 m y ligante ≥ 95 % del diseño (valores demo en `db.py`). Si alguna columna incumple, se abre una NCR; es mayor si falta más de 0,5 m o el ligante baja del 85 %.
- **Expediente de entrega** por elemento (`/dossier/{id}`), imprimible a PDF desde el navegador.
- **Registro de actividad**: quién hizo qué y cuándo.

## Limitaciones (dilas tú antes de que te las pregunten)

- Sin autenticación real: el selector «Acting as» simula roles. En producción: SSO (Entra ID) y permisos por rol.
- SQLite y un solo proceso: suficiente para una demo; en producción, PostgreSQL y almacenamiento de ficheros en S3 o similar.
- No sustituye a una plataforma comercial (Dalux, ACC…). La idea es demostrar el proceso y cómo integrar datos (máquina, sensores) en el sistema de calidad.
