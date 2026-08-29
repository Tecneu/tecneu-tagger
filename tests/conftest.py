# conftest.py — agrega src/ al path para importar los módulos de la app
# igual que en ejecución normal (main.py corre desde src/).
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
