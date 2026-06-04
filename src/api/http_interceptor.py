import logging

import requests
from requests.exceptions import RequestException, Timeout

from config import API_BASE_URL
from device_auth import DeviceAuth


class HTTPInterceptor:
    """Cliente HTTP del Tagger.

    Autenticación por API key PROPIA del dispositivo (header `X-API-Key`). La key
    se obtiene por ENROLAMIENTO automático en el primer arranque (ver
    `device_auth.DeviceAuth`): el build solo trae una *provisioning key* que
    únicamente sirve para enrolar, y cada máquina recibe su credencial
    individual, revocable de forma independiente. La app NO usa credenciales de
    un usuario humano (email/contraseña) ni sesiones.
    """

    def __init__(self):
        self.base_url = API_BASE_URL
        self.device_auth = DeviceAuth(base_url=API_BASE_URL)
        self.api_key = self.device_auth.get_api_key()
        self.max_retries = 3
        self.timeout = 2.5  # segundos

        print(f"API Base URL: {self.base_url}")
        if not self.api_key:
            logging.warning("Sin API key de dispositivo (enrolamiento pendiente o fallido).")
            print("ADVERTENCIA: dispositivo sin enrolar; revisa PROVISION_KEY / conexión.")

    def request(self, method, endpoint, params=None, data=None):
        """Petición HTTP autenticada con la API key del dispositivo.

        - Reintenta ante timeouts y 5xx (transitorios).
        - Ante 401/403 (key inválida/revocada) intenta re-enrolar UNA vez; si aun
          así falla, no reintenta más (requiere intervención).
        - 2xx/4xx se devuelven tal cual; el caller decide.
        """
        url = f"{self.base_url}{endpoint}"
        retries = 0
        reenrolled = False

        while retries < self.max_retries:
            if not self.api_key:
                self.api_key = self.device_auth.get_api_key()
                if not self.api_key:
                    logging.error("No se pudo obtener la API key del dispositivo.")
                    print("No se pudo obtener la API key del dispositivo.")
                    return None

            headers = {"X-API-Key": self.api_key}
            try:
                response = requests.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=data,
                    timeout=self.timeout,
                )

                if response.status_code in (401, 403):
                    if not reenrolled:
                        reenrolled = True
                        logging.warning(f"Auth {response.status_code}; re-enrolando dispositivo…")
                        print(f"Auth {response.status_code}; re-enrolando dispositivo…")
                        self.api_key = self.device_auth.reenroll()
                        if self.api_key:
                            continue
                    logging.error(f"Auth de dispositivo fallida ({response.status_code}) en {url}: {response.text}")
                    print(f"Auth de dispositivo fallida ({response.status_code}): {response.text}")
                    return None

                if response.status_code >= 500:
                    retries += 1
                    logging.warning(f"Error HTTP {response.status_code}: Reintentando ({retries}/{self.max_retries})")
                    print(f"Error HTTP {response.status_code}: Reintentando ({retries}/{self.max_retries})")
                    continue

                return response

            except Timeout:
                retries += 1
                logging.warning(f"Timeout alcanzado: Reintentando ({retries}/{self.max_retries})")
                print(f"Timeout alcanzado: Reintentando ({retries}/{self.max_retries})")
            except RequestException as e:
                logging.error(f"Error en la petición: {e}")
                print(f"Error en la petición: {e}")
                break

        logging.error(f"La solicitud a {url} falló después de {self.max_retries} intentos.")
        print(f"La solicitud a {url} falló después de {self.max_retries} intentos.")
        return None
