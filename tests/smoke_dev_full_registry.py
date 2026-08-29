# smoke_dev_full_registry.py — F-FULL-OPS (W3 · F-TAGGER)
"""Smoke REAL contra el backend de desarrollo (no lo corre pytest: es manual).

Ejercita el camino completo de la integración usando los módulos de la PROPIA
app (config → device_auth → http_interceptor → endpoints):

  1. Enrola el dispositivo (o reutiliza su key) contra el API de dev.
  2. `lookup` de un código real del registro abierto.
  3. Crea una fila de prueba (usuario de portal), la surte, y la marca
     etiquetada VIA el endpoint de servicio del Tagger (labeled) con cartón.
  4. Verifica el estado resultante con otro lookup y prueba el 409 humano
     (etiquetar una fila pendiente).
  5. REVIERTE: saca las filas de prueba del registro (estado `removed` con
     motivo) — dev queda limpio.

Uso (desde la raíz del repo, con el venv y `env/.env.development` armados):

    $env:SMOKE_EMAIL='usuario@tecneu.com'; $env:SMOKE_PASSWORD='...'
    .venv\\Scripts\\python.exe tests\\smoke_dev_full_registry.py

Requiere: TecneuAPI dev corriendo (API_BASE_URL del env) y un registro Full
ABIERTO con al menos una fila.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import requests  # noqa: E402

RETRIES = 12
WAIT_S = 5


def log(msg: str):
    print(f"[smoke] {msg}", flush=True)


def wait_for_api(base_url: str):
    for attempt in range(1, RETRIES + 1):
        try:
            response = requests.get(f"{base_url}/mercadolibre/full-registries/_check", timeout=4)
            log(f"API viva (HTTP {response.status_code}, intento {attempt})")
            return
        except requests.RequestException as exc:
            log(f"API no disponible aún ({exc.__class__.__name__}), intento {attempt}/{RETRIES}…")
            time.sleep(WAIT_S)
    raise SystemExit("El API de dev no respondió: levanta TecneuAPI y reintenta.")


def portal_login(base_url: str) -> str:
    email = os.environ.get("SMOKE_EMAIL")
    password = os.environ.get("SMOKE_PASSWORD")
    if not email or not password:
        raise SystemExit("Define SMOKE_EMAIL y SMOKE_PASSWORD (usuario de portal con permisos del registro Full).")
    for attempt in range(1, RETRIES + 1):
        try:
            response = requests.post(f"{base_url}/auth/login", json={"email": email, "password": password}, timeout=8)
            break
        except requests.RequestException:
            log(f"login: API rebotando, intento {attempt}/{RETRIES}…")
            time.sleep(WAIT_S)
    else:
        raise SystemExit("No se pudo hacer login (API caída).")
    if response.status_code != 200:
        raise SystemExit(f"Login falló ({response.status_code}): {response.text[:300]}")
    body = response.json()
    token = body.get("token") or body.get("access_token")
    if not token:
        raise SystemExit(f"Login sin token en la respuesta: {list(body.keys())}")
    log(f"Login de portal OK ({email})")
    return token


def portal(base_url: str, token: str, method: str, path: str, payload=None, params=None):
    for attempt in range(1, RETRIES + 1):
        try:
            response = requests.request(
                method,
                f"{base_url}{path}",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
                params=params,
                timeout=10,
            )
            return response.status_code, (response.json() if response.content else None)
        except requests.RequestException:
            log(f"{method} {path}: API rebotando, intento {attempt}/{RETRIES}…")
            time.sleep(WAIT_S)
    raise SystemExit(f"{method} {path} nunca respondió.")


def check(condition: bool, label: str):
    status = "✔" if condition else "✘"
    log(f"{status} {label}")
    if not condition:
        raise SystemExit(f"FALLÓ: {label}")


def main():
    # Los módulos de la app cargan env/.env.development al importarse.
    from api.endpoints import APIEndpoints
    from config import API_BASE_URL
    from full_registry import ALIVE_LABEL_STATES, build_labeled_payload, parse_lookup_response

    base_url = API_BASE_URL.rstrip("/")
    check(bool(base_url), f"API_BASE_URL configurada ({base_url})")
    wait_for_api(base_url)

    # ---------- 1. La app se enrola sola (device key con los 3 scopes) -------
    api = APIEndpoints()
    check(bool(api.interceptor.api_key), "Dispositivo enrolado (X-API-Key de servicio emitida)")

    # ---------- 2. Registro abierto + un código real -------------------------
    token = portal_login(base_url)
    status, registries = portal(base_url, token, "GET", "/mercadolibre/full-registries")
    check(status == 200, f"GET /full-registries → {status}")
    listing = registries.get("registries") if isinstance(registries, dict) else registries
    open_reg = next((r for r in listing or [] if r.get("status") == "open" or r.get("is_open")), None)
    check(open_reg is not None, "Hay un registro Full ABIERTO en dev")
    reg_id = str(open_reg.get("_id"))
    log(f"Registro abierto: «{open_reg.get('name')}» ({reg_id})")

    status, items_body = portal(base_url, token, "GET", f"/mercadolibre/full-registries/{reg_id}/items")
    check(status == 200, f"GET /:id/items → {status}")
    items = items_body.get("items") if isinstance(items_body, dict) else items_body
    existing = next((it for it in items or [] if it.get("inventory_id")), None)
    check(existing is not None, "El registro tiene al menos una fila con inventory_id")
    code = existing["inventory_id"]
    log(f"Código real del registro: {code} (fila #{existing.get('position')}, estado {existing.get('state')})")

    # ---------- 3. Lookup del Tagger (servicio, solo lectura) ----------------
    lk_status, lk_body = api.get_full_registry_lookup(code)
    lookup = parse_lookup_response(code, lk_status, lk_body)
    check(lookup.ok, f"lookup de servicio → HTTP {lk_status}")
    check(any(r.inventory_id == code for r in lookup.rows), "El lookup devuelve la(s) fila(s) del código")
    check(len(lookup.carton_colors) > 0, f"El lookup trae el catálogo de colores ({len(lookup.carton_colors)} cartones)")
    check(lookup.registry_name == open_reg.get("name"), "El lookup apunta al registro abierto")

    # ---------- 4. Fila de prueba: alta + pick + labeled del Tagger ----------
    status, added = portal(
        base_url,
        token,
        "POST",
        f"/mercadolibre/full-registries/{reg_id}/items",
        payload={"rows": [{"inventory_id": code, "qty": 1}], "dedupe": "new_line"},
    )
    check(status in (200, 201) and (added or {}).get("added"), f"Alta de fila de prueba → {status}")
    test_row = added["added"][0]
    test_row_id = str(test_row["_id"])
    log(f"Fila de prueba: {test_row_id} (línea {test_row.get('line_no')}, position {test_row.get('position')})")

    cleanup_ids = [test_row_id]
    try:
        # 4a. labeled sobre fila PENDIENTE → 409 INVALID_STATE (mensaje humano)
        st, body = api.post_full_registry_labeled(build_labeled_payload(test_row_id, [(1, 1)], prints=1, operator_name="Claude W3"))
        check(st == 409 and (body or {}).get("err", {}).get("code") == "INVALID_STATE", f"labeled en fila pendiente → 409 INVALID_STATE (fue {st})")

        # 4b. pick (portal) y labeled real del Tagger
        st, body = portal(
            base_url,
            token,
            "PATCH",
            f"/mercadolibre/full-registries/{reg_id}/items/{test_row_id}",
            payload={"action": "pick", "payload": {}},
        )
        check(st == 200, f"pick de la fila de prueba → {st}")

        st, body = api.post_full_registry_labeled(build_labeled_payload(test_row_id, [(1, 1)], prints=2, operator_name="Claude W3"))
        check(st == 200, f"labeled del Tagger → {st}")
        item = (body or {}).get("item") or {}
        check(item.get("state") == "boxed", f"la fila quedó en caja (state={item.get('state')})")
        boxes = item.get("boxes") or []
        check(len(boxes) == 1 and boxes[0].get("carton") == 1 and boxes[0].get("qty") == 1, "cartón y cantidad sellados")
        check((item.get("labeled") or {}).get("prints") == 2, "prints acumulados en labeled")
        by_name = str((item.get("labeled") or {}).get("by_name") or "")
        check("Claude W3" in by_name, f"operador viaja en el sello ({by_name})")

        # 4c. lookup posterior: la fila de prueba aparece en caja
        lk_status, lk_body = api.get_full_registry_lookup(code)
        lookup2 = parse_lookup_response(code, lk_status, lk_body)
        fresh = next((r for r in lookup2.rows if r.id == test_row_id), None)
        check(fresh is not None and fresh.state == "boxed", "lookup posterior refleja el encajado")
        check(fresh.boxes == [(1, 1)], "lookup posterior trae el cartón asignado")
        alive = [r for r in lookup2.rows if r.state in ALIVE_LABEL_STATES]
        log(f"Filas vivas del código tras la prueba: {len(alive)}")
    finally:
        # ---------- 5. REVERTIR: sacar las filas de prueba (motivo sellado) ---
        for row_id in cleanup_ids:
            st, _ = portal(
                base_url,
                token,
                "PATCH",
                f"/mercadolibre/full-registries/{reg_id}/items/{row_id}",
                payload={"action": "remove", "payload": {"reason": "Prueba W3 Tagger — revertida (smoke)"}},
            )
            log(f"remove fila de prueba {row_id} → {st}")

    log("SMOKE COMPLETO ✅ — dev queda limpio (filas de prueba en estado removed con motivo).")


if __name__ == "__main__":
    main()
