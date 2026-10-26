# Despliegue de QTrace

La guía completa y actualizada está en [OPERATIONS.md](OPERATIONS.md). Incluye Windows, Linux, Docker, HTTPS, cuentas, copias de seguridad y restauración.

## Demostración local

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe scripts/demo.py
```

Abre http://127.0.0.1:8010. Los usuarios, datos y aprobaciones de este modo son ficticios. Reiniciar conserva los datos. El botón de reset se habilita expresamente en este lanzador; úsalo únicamente con datos de demostración.

## Uso autenticado

La aplicación arranca por defecto en modo autenticado y exige cuentas individuales y un secreto de sesión. Crea las cuentas con `scripts/accounts.py`, utiliza HTTPS y configura el origen público exacto. Para Docker, aplica `docker-compose.auth.yml` además del archivo base.

Las aprobaciones de nuevas revisiones exigen un revisor distinto del autor en modo autenticado. Las identidades simuladas del modo demo no son una medida de seguridad.

No reutilices los datos ficticios como registros reales. Haz una copia antes de actualizar. `scripts/backup.py` crea copias verificadas y restaura exclusivamente en una carpeta nueva; consulta la guía completa antes de cambiar un servicio existente.

La aplicación incluye herramientas de recuperación, pero no instala automáticamente un calendario de copias, monitorización externa ni infraestructura de producción.
