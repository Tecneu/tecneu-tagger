# Tecneu Tagger

App de escritorio (**PyQt5**) para **imprimir etiquetas ZPL** en impresoras térmicas.
Busca un producto de Mercado Libre por su **código de barras / `inventory_id`**
contra la API de Tecneu (**TecneuAPI**), obtiene el ZPL de la etiqueta + imágenes
+ relaciones, y lo envía a la impresora.

Desde **F-FULL-OPS (W3)** la app además está **integrada al Registro de envíos
Full** nativo: al escanear muestra el plan de la fila del registro abierto y, al
imprimir, registra el etiquetado (cartón + cantidad + operador) directamente en
el registro. Ver [Registro Full](#-integración-con-el-registro-de-envíos-full).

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
2. Crea **una** *provisioning key* para el Tagger (solo la primera vez por entorno).
   Desde F-FULL-OPS los scopes otorgables incluyen los del **registro Full**:
   ```bash
   npx ts-node src/scripts/manage-service-client.ts create \
     --kind provisioning --name "Tecneu Tagger (dev)" \
     --scopes devices.enroll \
     --grantable-scopes "mercadolibre.items.read,full_registry.read,full_registry.write"
   ```
   Copia el secreto `tcn_pk_…` que imprime (se muestra **una sola vez**).

   > Si la provisioning key existente NO trae los scopes `full_registry.*`, la
   > app sigue funcionando para imprimir; la franja del registro quedará en
   > «sin conexión» (la auth de servicio no alcanza). Emite una provisioning
   > key nueva con los 3 scopes y borra la `device_api_key` local para
   > re-enrolar (ver Reset local).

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

## 📦 Integración con el Registro de envíos Full

Desde **F-FULL-OPS (W3 · F-TAGGER)** la app habla con el módulo nativo
«Registro de envíos Full» de TecneuAPI (el reemplazo del Excel de Full):

### Qué hace

- **Al escanear/pegar un código** (inventory_id o ZPL — la app extrae el
  código), además de la ficha consulta
  `GET /mercadolibre/full-registries/service/lookup?inventory_id=` y muestra la
  **franja del registro**: nombre del registro abierto, la(s) fila(s) del
  código con su plan (cantidad a enviar, estado, quién surtió, problemas
  abiertos) y los **cartones asignados con su color real** del catálogo. Si el
  código tiene varias líneas (recolectas parciales), hay **selector de fila**.
- **Al iniciar una impresión**, con la impresión YA corriendo, se abre el
  **diálogo de cartón**: cartón(es) con color + unidades (multi-caja nativo),
  operador (persistente, con recientes) y el número de impresiones. Al
  aceptar se manda `POST /mercadolibre/full-registries/service/labeled`
  → la fila queda **etiquetada + encajada** en el registro, sellada con el
  dispositivo y el operador. «Omitir» siempre está disponible.
- **La impresión NUNCA se bloquea por el registro**: sin conexión, el
  etiquetado queda en una **cola visible** (aviso ámbar bajo el contador) que
  se reenvía sola cada 30 s y **sobrevive reinicios** de la app (QSettings).
  Los rechazos definitivos del API (fila ya confirmada, registro cerrado,
  fila movida por otro colaborador) se muestran con su mensaje humano y NO se
  reintentan. En cambio, el rechazo por **envío en cierre**
  (`REGISTRY_CLOSING`, filas congeladas mientras corre el asistente) es
  transitorio: el aviso dice «El envío se está cerrando, se reintentará» y la
  entrada **sigue en cola**, porque si el cierre se aborta las filas se
  descongelan y el etiquetado debe llegar igual. Cada intento viaja con la
  clave de idempotencia `client_op_id` (el id de la entrada), así que un
  reintento tras timeout no duplica impresiones ni pisa cartones.
- **Panel de datos de publicación**: título completo, estado (chip de color),
  variante, resumen de relaciones y ubicaciones formateadas.
- **Historial de la sesión** (`Ctrl+J`): hora, código, producto, copias,
  cartones y estado del envío al registro de cada impresión.

### Estados de la fila (máquina del registro)

`Pendiente de surtir → Surtida → En caja → Confirmada` (+ `Sacada del envío`).
El Tagger etiqueta filas **surtidas o en caja**; sobre una fila pendiente el
API responde `409 INVALID_STATE` y la app lo explica (se permite intentar —
el servidor es la autoridad). Re-imprimir una fila ya encajada ofrece
«mantener lo ya encajado» (suma impresiones sin tocar cartones).

### Scopes y credenciales

La misma **API key de dispositivo** del enrolamiento cubre todo; la
provisioning key debe otorgar: `mercadolibre.items.read`,
`full_registry.read`, `full_registry.write` (ver Paso 0). No hay variables de
entorno nuevas: siguen siendo solo `PROVISION_KEY` y `API_BASE_URL`.

### Atajos de teclado

| Atajo | Acción |
| --- | --- |
| `Ctrl+F` | Foco a la barra de búsqueda (listo para escanear) |
| `Ctrl+J` | Historial de impresiones de la sesión |
| `Ctrl+D` | Estado del sistema (salud + bitácora) |
| `Ctrl+R` | Reimprimir lo último impreso |
| `Ctrl+P` | Pendientes del registro Full abierto |
| `Ctrl+B` | Buscar publicaciones (búsqueda global) |
| `Ctrl+H` | Mostrar/ocultar carrusel y relaciones |
| `Ctrl+G` | Quitar foco |
| `F1` | Atajos de teclado (referencia en la UI) |

---

## 🩺 Diagnóstico, indicadores y utilidades (F-TAGGER-POT)

### Franja inferior (siempre visible)

Al pie de la ventana vive una franja con dos líneas: el **semáforo de salud**
(resultado del último self-test) y los **indicadores de productividad**. Clic
en la franja (o `Ctrl+D`) abre el **Estado del sistema**.

### Estado del sistema (`Ctrl+D`)

- **Salud**: conexión con el API (latencia real), credencial del dispositivo
  (auth + scope del registro Full validados con una sonda al lookup),
  impresora (existencia, fuera-de-línea y **cola ZPL atorada** vía trabajos de
  Windows), etiquetados pendientes por enviar y versión de la app. El
  self-test corre al arrancar (si algo falla se avisa en el status) y se
  repite solo cada minuto; también se puede re-ejecutar con un botón.
- **Bitácora**: visor en vivo de los últimos ~3000 eventos internos con
  filtro por nivel, exportación a `.txt` y acceso directo a la carpeta
  `Documents/LogTTagger`. Las **excepciones no manejadas** (hilo principal,
  slots de Qt e hilos de trabajo) se capturan y quedan en la bitácora
  persistente en vez de matar la app; además se intenta un reporte
  fire-and-forget al API (contrato propuesto, degradable).

### Indicadores

- **Etiquetas impresas** por sesión / hoy / última hora + **ritmo proyectado**
  (ventana de 20 min). El conteo es por tick REAL del hilo de impresión (lo
  que salió, no lo que se pidió) y los eventos persisten 48 h en QSettings:
  «Hoy» sobrevive reinicios.
- **Progreso del registro Full abierto** (X/Y filas etiquetadas+encajadas y
  unidades): se alimenta del `totals_cache` que ya devuelve el POST labeled
  y, cuando el API publique el endpoint de resumen (ver contratos), de un
  sondeo ligero cada minuto.
- El **plan del código en pantalla se refresca solo** cada minuto (sin
  spinner): si otro colaborador surte/encaja/confirma la fila, el panel lo
  refleja conservando la fila que el operador eligió.

### Utilidades

- **Reimpresión rápida**: `Ctrl+R` relanza lo último impreso; doble clic en
  un renglón del historial (`Ctrl+J`) recarga esa etiqueta lista para
  imprimir. Ambas pasan por el flujo normal (diálogo de cartón incluido).
- **Pendientes del registro** (`Ctrl+P`): las filas del envío abierto que aún
  no se etiquetan, con filtro; doble clic busca el código y lo deja listo.
- **Búsqueda global** (`Ctrl+B`): por título / SKU / código cuando la
  etiqueta física no está a la mano.
- **Export CSV** de la actividad de la sesión (botón en el historial) y de la
  bitácora (botón en el Estado del sistema).
- En estas ventanas de consulta los atajos globales quedan suspendidos:
  `Espacio`/`Supr` ya no pausan ni detienen la impresión mientras navegas.

### Contratos del API (IMPLEMENTADOS en TecneuAPI el 29/08/2026 — commit 1435a57d)

El cliente ya los consume con **degradación silenciosa** (si la ruta no
existe lo explica o deja de sondear — nada truena):

1. `GET /mercadolibre/full-registries/service/summary` — scope
   `full_registry.read`. 200 `{registry: {_id, name, status}, totals_cache}`;
   404 `{err: {code: 'NO_OPEN_REGISTRY'}}`. Progreso X/Y sin cargar filas.
2. `GET /mercadolibre/full-registries/service/pending?limit=200` — scope
   `full_registry.read`. 200 `{registry, rows: [...], totals_cache}` con las
   filas del registro abierto en `state ∈ {pending, picked, boxed}` y
   `labeled.prints` en 0 (forma de fila = la del lookup), orden por
   `position`; 404 `NO_OPEN_REGISTRY`.
3. `GET /mercadolibre/items/service/search?q=&limit=20` — scope
   `mercadolibre.items.read`. 200 `{items: [{inventory_id, title, status,
   sku, variation_label}]}` buscando por título/SKU/inventory_id.
4. `POST /service/app-errors` — cualquier API key de servicio válida. Body
   `{app, version, device_id, hostname, context, stack, occurred_at}` → 201.
   Reporte de crashes de la flota (máx. 5 por sesión desde el cliente).

### Smoke real contra dev

```powershell
$env:SMOKE_EMAIL='usuario@tecneu.com'; $env:SMOKE_PASSWORD='...'
.venv\Scripts\python.exe tests\smoke_dev_full_registry.py
```

Enrola el dispositivo, hace lookup de un código real del registro abierto,
crea una fila de prueba, la surte, la etiqueta vía el endpoint del Tagger,
verifica el 409 humano y **revierte todo** (filas de prueba a `removed` con
motivo).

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
  main.py                 # entry point (QApplication + MainWindow + captura de crashes)
  config.py               # carga env (.env.development | .env.production.enc), rutas, constantes, APP_VERSION
  device_auth.py          # enrolamiento + API key de dispositivo (QSettings)
  encrypt_env.py          # encripta env/.env.production -> .enc
  full_registry.py        # F-FULL-OPS: parseo del lookup/pendientes + cola de labeled con reintentos
  diagnostics.py          # F-TAGGER-POT: bitácora en memoria, crash capture, chequeos de salud
  metrics.py              # F-TAGGER-POT: contadores de productividad + progreso del registro
  api/
    http_interceptor.py   # cliente HTTP con X-API-Key (+ re-enrolar en 401/403, con cooldown)
    endpoints.py          # items + lookup/labeled del registro Full + contratos propuestos
  ui/                     # ventana principal y widgets
    full_registry_panel.py    # franja del registro (plan, selector de fila, chips de cartón)
    carton_dialog.py          # diálogo de cartón al imprimir (multi-caja + operador)
    item_info_panel.py        # datos de la publicación (título, estado, variante, ubicaciones)
    session_history_window.py # historial de la sesión (Ctrl+J) + reimpresión + export CSV
    dashboard_strip.py        # franja inferior: semáforo de salud + indicadores
    health_window.py          # Estado del sistema (Ctrl+D): salud + bitácora
    pending_rows_window.py    # pendientes del registro Full (Ctrl+P)
    global_search_window.py   # búsqueda global de publicaciones (Ctrl+B)
    shortcuts_dialog.py       # atajos de teclado (F1)
  workers/                # tareas en segundo plano (búsqueda / ZPL / lookup / salud / API genérico)
  utils/, custom_widgets/ # helpers de UI (printer_health, export CSV, overlays)
env/                      # .env.* (gitignored) — PROVISION_KEY, API_BASE_URL
assets/, hooks/, tests/   # tests: pytest + smoke_dev_full_registry.py (manual, dev real)
main.spec, InnoSetup.iss  # build del .exe / instalador
```

---

## 🧰 IntelliJ IDEA (opcional)

- En `Project Structure` (Ctrl+Alt+Shift+S) → SDK → *Add Interpreter* → **Pipenv
  Environment**. Base interpreter: `…\.pyenv\pyenv-win\versions\3.12.1\python.exe`.
- Deja el `.iml` sin SDK fijo para que el IDE lo resuelva del proyecto.
- (Opcional) Black desde el IDE: `pip install black[d]` + plugin **BlackConnect**
  apuntando a `…\.pyenv\pyenv-win\shims\blackd.bat`.
