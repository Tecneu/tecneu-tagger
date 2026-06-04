# Tecneu Tagger

App de escritorio (**PyQt5**) para **imprimir etiquetas ZPL** en impresoras térmicas.
Busca un producto de Mercado Libre por su **código de barras / `inventory_id`**
contra la API de Tecneu (**TecneuAPI**), obtiene el ZPL de la etiqueta + imágenes
+ relaciones, y lo envía a la impresora.

> **Autenticación (importante):** la app se identifica con su **propia API key de
> servicio** — **NO** usa usuario/contraseña. En el primer arranque se *enrola*
> usando una *provisioning key* embebida y obtiene su credencial de dispositivo.
> Ver [Autenticación](#-autenticación-api-key-de-servicio--enrolamiento).

---

## ✅ Requisitos

- **Windows**
- **Python 3.12.1** (ver [`.python-version`](.python-version) y [`Pipfile`](Pipfile)) — gestionado con **pyenv-win**.
- **pipenv** (gestor de entorno/dependencias).
- El backend **TecneuAPI** corriendo y accesible (en dev: `http://localhost:3000`).

---

## 🚀 Flujo de ejecución en DESARROLLO (paso a paso)

### Paso 0 — Backend corriendo + *provisioning key*

La app **no funciona sin el backend**. En el repo **TecneuAPI**:

1. Levanta el servidor de desarrollo (escucha en el puerto **3000**):
   ```bash
   npm run dev
   ```
2. Crea **una** *provisioning key* para el Tagger (solo la primera vez por entorno):
   ```bash
   npx ts-node src/scripts/manage-service-client.ts create \
     --kind provisioning --name "Tecneu Tagger (dev)" \
     --scopes devices.enroll --grantable-scopes mercadolibre.items.read
   ```
   Copia el secreto `tcn_pk_…` que imprime (se muestra **una sola vez**).

### Paso 1 — pyenv-win + Python 3.12.1

1. Instala **pyenv-win** (PowerShell):
   ```powershell
   Invoke-WebRequest -UseBasicParsing -Uri https://raw.githubusercontent.com/pyenv-win/pyenv-win/master/pyenv-win/install-pyenv-win.ps1 -OutFile "$env:TEMP\install-pyenv-win.ps1"; & "$env:TEMP\install-pyenv-win.ps1"
   ```
   Cierra y reabre la terminal para que tome el `PATH` (debe incluir `…\.pyenv\pyenv-win\shims` y `…\bin`).
2. Instala y fija la versión que pide el proyecto:
   ```bash
   pyenv install 3.12.1
   pyenv local 3.12.1      # dentro de la carpeta del proyecto (escribe .python-version)
   python --version        # debe decir 3.12.1
   ```

### Paso 2 — pipenv + dependencias

```bash
python -m pip install pipenv      # o: pip install --user pipenv
pyenv rehash                       # para detectar el shim de pipenv
pipenv sync                        # instala SOLO runtime desde Pipfile.lock (determinista)
# alternativas:
#   pipenv install --dev           # runtime + herramientas de dev (black, mypy, pytest…)
#   pipenv install --deploy --ignore-pipfile   # estricto contra el lock (producción)
```

### Paso 3 — Configurar el entorno (`env/.env.development`)

```dotenv
# Provisioning key del Paso 0 — SOLO sirve para enrolar el dispositivo.
PROVISION_KEY=tcn_pk_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# El backend de desarrollo escucha en el 3000.
API_BASE_URL=http://localhost:3000
```

> `env/` está **gitignored** (no se commitea). En producción la app lee
> `env/.env.production.enc` (encriptado) — ver [Build](#-build-exe--instalador).

### Paso 4 — Ejecutar

```bash
pipenv run python src/main.py
```

- En el **primer arranque** la app se **enrola**: usa `PROVISION_KEY` para pedir su
  **propia API key de dispositivo** al backend (`POST /service/devices/enroll`), la
  guarda en `QSettings` y la reutiliza en cada ejecución.
- Escribe un `inventory_id` (código de barras), p. ej. `ZAWQ54304`, presiona Enter
  y verás el ZPL + la vista previa de la etiqueta.

---

## 🔐 Autenticación (API key de servicio / enrolamiento)

Esta app es un **cliente de servicio** (máquina-a-máquina), **no** un usuario:

- El build trae **solo** una `PROVISION_KEY` (prefijo `tcn_pk_`) cuyo **único permiso
  es enrolar** (`devices.enroll`). No da acceso a datos.
- En el primer arranque, [`src/device_auth.py`](src/device_auth.py) genera un
  `device_id` estable (MachineGuid de Windows, con fallback a un UUID), llama a
  `POST /service/devices/enroll` y recibe la **API key propia de esta máquina**
  (prefijo `tcn_sk_`, scope `mercadolibre.items.read`). Se guarda en `QSettings`
  (`device_api_key`).
- Las peticiones de items van con el header `X-API-Key: <device key>`
  ([`src/api/http_interceptor.py`](src/api/http_interceptor.py)). Ante `401/403`
  la app intenta **re-enrolar** una vez.
- **Gestión / revocación:** desde el Admin Portal → *Tecneu → Flota / Dispositivos*,
  o con el script `manage-service-client.ts` del backend.

**Reset local** (forzar re-enrolamiento): borra la clave `device_api_key` del
registro en `HKCU\Software\Tecneu\TecneuTagger`.

---

## 🧪 Tests, formato y calidad

```bash
pipenv run pytest                         # todos los tests (pytest + pytest-qt)
pipenv run pytest tests/test_carousel.py  # un archivo específico
pipenv run format                         # black + isort
pipenv run lint                           # flake8 (F401) + pylint
pipenv run typecheck                      # mypy
```

---

## 🏭 Crear la app de PRODUCCIÓN (paso a paso)

Todo el empaquetado está automatizado en [`build-prod.ps1`](build-prod.ps1) — el análogo del
`deploy.ps1` del backend. En **un comando** encripta el env, arma el `.exe` y compila el
instalador protegido por contraseña, **sin abrir la UI de Inno Setup**.

### Requisitos (una sola vez)
- [Inno Setup 6](https://jrsoftware.org/isdl.php) instalado.
- `pipenv install` hecho (ver "Pipenv" arriba).

### A) Configurar producción (una sola vez)
1. **Emitir la provisioning key de PRODUCCIÓN.** Es **distinta** a la de dev: vive en la BD de
   producción (Atlas), no en la local. Desde el repo **TecneuAPI**, con tu IP en el whitelist de Atlas:
   ```powershell
   $env:APP_ENV='production'; npx ts-node src/scripts/manage-service-client.ts create --kind provisioning --name "Tecneu Tagger" --scopes devices.enroll --grantable-scopes mercadolibre.items.read
   ```
   Copia el secreto `tcn_pk_…` (se muestra una sola vez).
2. **Ponerla en `env/.env.production`** (este archivo NO se commitea):
   ```dotenv
   PROVISION_KEY=tcn_pk_...
   API_BASE_URL=https://api.tecneu.com
   ```
   PyInstaller la **encripta** dentro del `.exe`; el texto plano nunca se distribuye.
3. (Opcional) Cambia la **contraseña del instalador** en `InnoSetup.iss` → `#define InstallPassword`
   (o al compilar: `ISCC.exe /DInstallPassword="otra-clave" InnoSetup.iss`).

### B) Generar el instalable (cada vez)
```powershell
cd C:\ruta\a\TecneuTagger
powershell -ExecutionPolicy Bypass -File build-prod.ps1
```
Resultado: **`Output\TTaggerSetup.exe`** (protegido por contraseña; trae la PROVISION_KEY de prod cifrada).

### C) Instalar en una computadora de la flota
1. Copia `TTaggerSetup.exe` a la PC y ejecútalo.
2. Ingresa la **contraseña de instalación** → instala.
3. **En el primer arranque la app se enrola sola** (la provision key obtiene su API key de
   dispositivo propia) y queda lista. No hay que configurar nada por máquina.

### D) Subir versión / actualizar
- Cambia `#define MyAppVersion` en `InnoSetup.iss`.
- Vuelve a correr `build-prod.ps1` y redistribuye el nuevo `TTaggerSetup.exe`.

### Gestionar la flota
Las máquinas enroladas aparecen en el Admin Portal → **Tecneu → Flota / Dispositivos**
(hostname, último uso, y **revocar** la credencial de un equipo dado de baja o perdido).

---

## 🗂️ Estructura

```
src/
  main.py                 # entry point (QApplication + MainWindow)
  config.py               # carga env (.env.development | .env.production.enc), rutas, constantes
  device_auth.py          # enrolamiento + API key de dispositivo (QSettings)
  encrypt_env.py          # encripta env/.env.production -> .enc
  api/
    http_interceptor.py   # cliente HTTP con X-API-Key (+ re-enrolar en 401/403)
    endpoints.py          # GET /mercadolibre/items/{inventory_id}
  ui/                     # ventana principal y widgets
  workers/                # tareas en segundo plano (búsqueda / ZPL)
  utils/, custom_widgets/ # helpers de UI
env/                      # .env.* (gitignored) — PROVISION_KEY, API_BASE_URL
assets/, hooks/, tests/
main.spec, InnoSetup.iss  # build del .exe / instalador
```

---

## 🧰 IntelliJ IDEA (opcional)

- En `Project Structure` (Ctrl+Alt+Shift+S) → SDK → *Add Interpreter* → **Pipenv
  Environment**. Base interpreter: `…\.pyenv\pyenv-win\versions\3.12.1\python.exe`.
- Deja el `.iml` sin SDK fijo para que el IDE lo resuelva del proyecto.
- (Opcional) Black desde el IDE: `pip install black[d]` + plugin **BlackConnect**
  apuntando a `…\.pyenv\pyenv-win\shims\blackd.bat`.
