import logging
import platform
import socket
import uuid
from typing import Optional

import requests
from PyQt5.QtCore import QSettings

from config import API_BASE_URL, PROVISION_KEY


def _windows_machine_guid() -> Optional[str]:
    """MachineGuid de Windows (estable por instalación de SO)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
            val, _ = winreg.QueryValueEx(k, "MachineGuid")
            return str(val)
    except Exception:
        return None


def get_device_id(settings: QSettings) -> str:
    """Identificador estable de la máquina. Prioriza el MachineGuid de Windows;
    si no está disponible, genera y persiste un UUID local."""
    guid = _windows_machine_guid()
    if guid:
        return f"win-{guid}"
    existing = settings.value("device_id", None)
    if existing:
        return str(existing)
    new_id = f"gen-{uuid.uuid4()}"
    settings.setValue("device_id", new_id)
    return new_id


class DeviceAuth:
    """Gestiona la credencial PROPIA del dispositivo (per-machine API key).

    En el primer arranque (o si no hay key local) se ENROLA usando la provisioning
    key embebida (PROVISION_KEY): el backend emite una API key individual para
    esta máquina, que se guarda localmente y se reutiliza. La provisioning key
    solo sirve para enrolar; nunca se usa para leer datos.
    """

    APP_NAME = "tecneu-tagger"

    def __init__(self, base_url: str = API_BASE_URL, provision_key: str = PROVISION_KEY, enroll_timeout: float = 8.0):
        self.settings = QSettings("Tecneu", "TecneuTagger")
        self.base_url = base_url
        self.provision_key = provision_key
        self.enroll_timeout = enroll_timeout
        self.device_id = get_device_id(self.settings)

    def get_api_key(self) -> Optional[str]:
        """Devuelve la API key del dispositivo (de almacenamiento local) o enrola."""
        key = self.settings.value("device_api_key", None)
        if key:
            return str(key)
        return self.enroll()

    def reenroll(self) -> Optional[str]:
        """Borra la key local y vuelve a enrolar (rotación / recuperación)."""
        self.settings.remove("device_api_key")
        return self.enroll()

    def enroll(self) -> Optional[str]:
        if not self.provision_key:
            logging.error("PROVISION_KEY no configurada: no se puede enrolar el dispositivo.")
            print("ERROR: PROVISION_KEY no configurada (revisa el .env).")
            return None

        url = f"{self.base_url}/service/devices/enroll"
        body = {
            "device_id": self.device_id,
            "hostname": socket.gethostname(),
            "platform": platform.platform(),
            "app": self.APP_NAME,
        }
        try:
            resp = requests.post(
                url,
                headers={"X-API-Key": self.provision_key},
                json=body,
                timeout=self.enroll_timeout,
            )
        except requests.RequestException as e:
            logging.error(f"Error de red al enrolar el dispositivo: {e}")
            print(f"Error de red al enrolar el dispositivo: {e}")
            return None

        if resp.status_code == 201:
            api_key = resp.json().get("api_key")
            if api_key:
                self.settings.setValue("device_api_key", api_key)
                logging.info("Dispositivo enrolado correctamente.")
                print("Dispositivo enrolado correctamente.")
                return api_key
            logging.error("Enrolamiento sin 'api_key' en la respuesta.")
            print("Enrolamiento sin 'api_key' en la respuesta.")
            return None

        logging.error(f"Enrolamiento falló ({resp.status_code}): {resp.text}")
        print(f"Enrolamiento falló ({resp.status_code}): {resp.text}")
        return None
