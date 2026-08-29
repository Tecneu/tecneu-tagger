from typing import Any, Optional, Tuple

from .http_interceptor import HTTPInterceptor

# Resultado estándar de los endpoints del registro Full:
#   (status_code, body) — status_code None = fallo de transporte (sin conexión,
#   timeout agotado o auth de dispositivo irrecuperable); body es el JSON de la
#   respuesta (o None si no lo hubo / no parseó).
RegistryResponse = Tuple[Optional[int], Optional[Any]]


def _to_registry_response(response) -> RegistryResponse:
    if response is None:
        return None, None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


class APIEndpoints:
    def __init__(self):
        """Initialize the API client."""
        self.interceptor = HTTPInterceptor()

    def get_mercadolibre_item(self, inventory_id, query_params):
        """Example of using the interceptor for the `get_items` API endpoint.

        Args:
            inventory_id (str): The ID of the item to retrieve.
            query_params (dict): The query parameters for the request.

        Returns:
            dict or None: The response data if successful, None otherwise.
        """
        endpoint = f"/mercadolibre/items/{inventory_id}"
        print(f"ENDPOINT ===========> {endpoint}")
        response = self.interceptor.request("GET", endpoint, params=query_params)
        if response and response.status_code == 200:
            return response.json()
        return None

    # ------------------------------------------------------------------
    # F-FULL-OPS — Registro nativo de envíos Full (scope full_registry.*)
    # ------------------------------------------------------------------

    def get_full_registry_lookup(self, inventory_id: str) -> RegistryResponse:
        """Consulta la(s) fila(s) del registro Full ABIERTO para un código.

        GET /mercadolibre/full-registries/service/lookup?inventory_id=
        (scope `full_registry.read`). El body de éxito trae `registry`, `rows`,
        `cartons_in_use` y `carton_colors`; los errores viajan como
        `{err: {msg, code}}` (p. ej. NO_OPEN_REGISTRY, AMBIGUOUS_REGISTRY).
        """
        response = self.interceptor.request(
            "GET",
            "/mercadolibre/full-registries/service/lookup",
            params={"inventory_id": inventory_id},
        )
        return _to_registry_response(response)

    def post_full_registry_labeled(self, payload: dict) -> RegistryResponse:
        """Marca una fila del registro como etiquetada+encajada AL IMPRIMIR.

        POST /mercadolibre/full-registries/service/labeled (scope
        `full_registry.write`). Payload: `{registry_item_id, carton | cartons:
        [{carton, qty}], qty?, prints?, operator_name?}`. Sin reintento ante
        timeout: la escritura pudo haberse aplicado y reintentar la duplicaría
        (la cola de reintentos de `full_registry.py` decide con criterio).
        """
        response = self.interceptor.request(
            "POST",
            "/mercadolibre/full-registries/service/labeled",
            data=payload,
            timeout=8.0,
            retry_on_timeout=False,
        )
        return _to_registry_response(response)

    # ------------------------------------------------------------------
    # F-TAGGER-POT — contratos del API (implementados 29/08/2026; el cliente degrada solo
    # mientras el servidor no los publique; ver README «Contratos propuestos»)
    # ------------------------------------------------------------------

    def get_full_registry_summary(self) -> RegistryResponse:
        """Resumen del registro Full abierto (progreso X de Y, sin filas).

        PROPUESTO: GET /mercadolibre/full-registries/service/summary (scope
        `full_registry.read`) → 200 {registry: {_id, name, status},
        totals_cache} | 404 NO_OPEN_REGISTRY. Mientras no exista, el cliente
        lo detecta y deja de sondear (metrics.parse_summary_response).
        """
        response = self.interceptor.request("GET", "/mercadolibre/full-registries/service/summary")
        return _to_registry_response(response)

    def get_full_registry_pending(self, limit: int = 200) -> RegistryResponse:
        """Filas del registro abierto que aún NO se etiquetan (precarga de cola).

        PROPUESTO: GET /mercadolibre/full-registries/service/pending (scope
        `full_registry.read`) → 200 {registry, rows: [fila ligera], totals_cache}
        con state ∈ {pending, picked, boxed} y labeled.prints en 0, orden por
        position. 404 NO_OPEN_REGISTRY si no hay envío abierto.
        """
        response = self.interceptor.request(
            "GET",
            "/mercadolibre/full-registries/service/pending",
            params={"limit": limit},
        )
        return _to_registry_response(response)

    def search_items(self, query: str, limit: int = 20) -> RegistryResponse:
        """Búsqueda global de publicaciones por título / SKU / código.

        PROPUESTO: GET /mercadolibre/items/service/search (scope
        `mercadolibre.items.read`) → 200 {items: [{inventory_id, title,
        status, sku, variation_label}]}. Degradable si aún no existe.
        """
        response = self.interceptor.request(
            "GET",
            "/mercadolibre/items/service/search",
            params={"q": query, "limit": limit},
        )
        return _to_registry_response(response)

    # def create_item(self, data):
    #     """Example of a POST request to create a new item.
    #
    #     Args:
    #         data (dict): The payload to create a new item.
    #
    #     Returns:
    #         dict or None: The response data if successful, None otherwise.
    #     """
    #     endpoint = "/items"
    #     response = self.interceptor.request("POST", endpoint, json=data)
    #     if response and response.status_code == 201:
    #         return response.json()
    #     return None
    #
    # def update_item(self, item_id, data):
    #     """Example of a PUT request to update an existing item.
    #
    #     Args:
    #         item_id (str): The ID of the item to update.
    #         data (dict): The payload containing updated fields.
    #
    #     Returns:
    #         dict or None: The response data if successful, None otherwise.
    #     """
    #     endpoint = f"/items/{item_id}"
    #     response = self.interceptor.request("PUT", endpoint, json=data)
    #     if response and response.status_code == 200:
    #         return response.json()
    #     return None
