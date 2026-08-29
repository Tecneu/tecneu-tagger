# config.py
import base64
import ctypes
import ctypes.wintypes
import logging
import os
import sys
from io import StringIO
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from dotenv import load_dotenv


# --- Configuración de logging centralizada ---
def get_documents_folder():
    """
    Obtiene la ruta del directorio "Mis Documentos" de Windows de forma dinámica,
    utilizando la API de Windows. Si ocurre algún error, se utiliza como respaldo
    la carpeta "Documents" en el directorio home del usuario.
    """
    try:
        CSIDL_PERSONAL = 5  # Identificador para "Mis Documentos"
        SHGFP_TYPE_CURRENT = 0  # Valor actual, no el predeterminado
        buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_PERSONAL, None, SHGFP_TYPE_CURRENT, buf)
        return buf.value
    except Exception as e:
        # En caso de error, se usa el directorio "Documents" del home (podría no ser exacto en sistemas localizados)
        return os.path.join(Path.home(), "Documents")


# Obtener la carpeta Documents de forma dinámica
documents_folder = get_documents_folder()
# Construir la ruta para los logs dentro de Documents
log_dir = os.path.join(documents_folder, "LogTTagger")

# Si el directorio no existe, lo creamos
if not os.path.exists(log_dir):
    try:
        os.makedirs(log_dir)
        print(f"Directorio creado: {log_dir}")
    except Exception as e:
        print(f"Error al crear el directorio {log_dir}: {e}")

# Definir la ruta completa del archivo de log
log_path = os.path.join(log_dir, "app.log")

# Configurar logging solo si aún no se han definido manejadores (para evitar reconfiguraciones)
if not logging.getLogger().hasHandlers():
    logging.basicConfig(
        level=logging.DEBUG,
        filename=log_path,
        filemode="a",  # Modo append para seguir registrando sin sobrescribir
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

# --- Fin de la configuración de logging ---


def generate_key(password: str, salt: bytes) -> bytes:
    """
    Deriva una clave de 32 bytes a partir de la contraseña y la sal usando PBKDF2HMAC.
    """
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000, backend=default_backend())
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def decrypt_env_file(enc_path: str, password: str) -> str:
    """
    Desencripta el archivo encriptado que contiene el .env y devuelve su contenido como string.
    Se asume que los primeros 16 bytes del archivo son la sal.
    """
    with open(enc_path, "rb") as f:
        data = f.read()
    salt = data[:16]
    encrypted = data[16:]
    key = generate_key(password, salt)
    fernet = Fernet(key)
    decrypted = fernet.decrypt(encrypted)
    return decrypted.decode("utf-8")


# Ejemplo: desencriptar el archivo .env.production.enc
# Define la contraseña utilizada para encriptar.
ENV_PASSWORD = "O6^A=G9mY0"

# Versión de la app (F-TAGGER-POT). Mantener sincronizada con MyAppVersion de
# InnoSetup.iss al generar el instalable.
APP_VERSION = "1.3.0"

# Valor máximo para el delay slider
MAX_DELAY = 50

if getattr(sys, "frozen", False):
    # Estamos en un ejecutable PyInstaller => producción
    # Si es así, usa la ruta de _MEIPASS
    BASE_ASSETS_PATH = Path(sys._MEIPASS) / "assets"
    BASE_ENV_PATH = Path(sys._MEIPASS) / "env"
    ENV_FILE = BASE_ENV_PATH / ".env.production.enc"

    try:
        decrypted_content = decrypt_env_file(str(ENV_FILE), ENV_PASSWORD)
        # Cargar el .env desde el string desencriptado EN MEMORIA (sin archivo
        # temporal). Evita el bug en Windows donde escribir el .tmp en la
        # codificación del sistema (cp1252) fallaba con caracteres no-ASCII
        # (p. ej. "→") y dejaba el env SIN cargar (API_BASE_URL vacío). Además
        # no deja los secretos desencriptados en un archivo temporal en disco.
        load_dotenv(stream=StringIO(decrypted_content))
    except Exception as e:
        logging.error(f"Error al cargar el .env de producción: {e}")
else:
    # Estamos corriendo como script normal => desarrollo
    # De lo contrario, usa la ruta relativa desde el archivo de script
    BASE_ASSETS_PATH = Path(__file__).resolve().parent.parent / "assets"
    BASE_ENV_PATH = Path(__file__).resolve().parent.parent / "env"
    ENV_FILE = BASE_ENV_PATH / ".env.development"
    load_dotenv(ENV_FILE)

# logging.debug(f"BASE_ASSETS_PATH: {BASE_ASSETS_PATH}")
# logging.debug(f"ENV_FILE: {ENV_FILE}")

# if getattr(sys, "frozen", False):
#     logging.debug("Ambiente: Producción (encriptado)")
# else:
#     logging.debug("Ambiente: Desarrollo (sin encriptar)")

# Ahora ya puedes leer variables de entorno en todo tu proyecto
# Autenticación de SERVICIO por ENROLAMIENTO. El build solo trae una
# "provisioning key" (PROVISION_KEY) que ÚNICAMENTE sirve para enrolar el
# dispositivo; el backend le emite a cada máquina su propia API key individual
# (ver device_auth.py). NO se usan credenciales de un usuario humano.
PROVISION_KEY = os.getenv("PROVISION_KEY", "")
API_BASE_URL = os.getenv("API_BASE_URL", "")

LABEL_SIZES = [
    {"title": "38x25mm", "value": "4_x_2_5"},
    {"title": "76x51mm", "value": "8_x_5"},
    {"title": '4x6"', "value": "6_x_4"},
    {"title": "5x2.5cm", "value": "5_x_2_5"},
]

__all__ = ["MAX_DELAY", "APP_VERSION", "BASE_ASSETS_PATH", "BASE_ENV_PATH", "LABEL_SIZES", "PROVISION_KEY", "API_BASE_URL", "log_path", "log_dir"]
