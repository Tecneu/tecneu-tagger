import ctypes
import json
import os
import re
import sys
from ctypes import wintypes

from PyQt5.QtCore import QSettings, QSize, Qt, QThreadPool, QTimer, QUrl
from PyQt5.QtGui import QColor, QIcon, QKeySequence, QMovie, QPixmap, QStandardItem, QStandardItemModel
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSlider,
    QSpacerItem,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from api.endpoints import APIEndpoints
from config import APP_VERSION, BASE_ASSETS_PATH, LABEL_SIZES, MAX_DELAY
from custom_widgets import ImageCarousel
from diagnostics import install_log_buffer
from font_config import FontManager
from full_registry import INVENTORY_ID_RE, LabeledDispatcher, parse_pending_response
from metrics import ActivityTracker, format_metrics_line, format_registry_line, parse_summary_response, parse_totals_cache
from print_thread import PrintThread
from utils import GlobalKeyEventFilter, OverlayMessage, list_printers_to_json, show_message_overlay
from workers.api_call_worker import ApiCallWorker
from workers.full_registry_lookup_worker import FullRegistryLookupWorker
from workers.health_check_worker import HealthCheckWorker
from workers.search_by_zpl_worker import ZplWorker
from workers.search_worker import SearchWorker

from .carton_dialog import CartonDialog
from .custom_widgets import CustomComboBox, CustomSearchBar, CustomTextEdit, SpinBoxWidget, ToggleSwitch, TransparentOverlayFrame
from .dashboard_strip import DashboardStrip
from .full_registry_panel import FullRegistryPanel
from .global_search_window import GlobalSearchWindow, parse_search_response
from .health_window import HealthWindow
from .item_info_panel import ItemInfoPanel
from .item_relationships_window import ItemRelationshipsWindow
from .pending_rows_window import PendingRowsWindow
from .session_history_window import SessionHistoryWindow
from .shortcuts_dialog import ShortcutsDialog
from .zpl_preview import LabelViewer

user32 = ctypes.windll.user32

# Declaramos la firma de SetWindowPos
# https://docs.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowpos
SetWindowPos = user32.SetWindowPos
SetWindowPos.argtypes = [
    wintypes.HWND,  # hWnd
    wintypes.HWND,  # hWndInsertAfter
    wintypes.INT,  # X
    wintypes.INT,  # Y
    wintypes.INT,  # cx
    wintypes.INT,  # cy
    wintypes.UINT,  # uFlags
]
SetWindowPos.restype = wintypes.BOOL

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

__all__ = ["MainWindow"]

json_printers = json.loads(list_printers_to_json())


class MainWindow(QWidget):
    """
    Clase principal de la ventana que gestiona la interfaz de usuario y las interacciones.
    """

    def __init__(self):
        super().__init__()
        self.settings = QSettings("Tecneu", "TecneuTagger")
        self.api = APIEndpoints()

        # Para gestionar tareas en segundo plano
        self.threadpool = QThreadPool()

        # Crea un overlay pero no lo muestres aún
        self.loading_overlay = None

        self.overlay_message = OverlayMessage(parent=self)

        self.updating_zpl_from_result = False
        self.is_programmatic_zpl_change = False  # Variable de control para cambios programáticos
        self.latest_item_data = None
        self.last_inventory_id = None

        # F-FULL-OPS — estado de la integración con el registro Full
        self.current_scan_code = None  # último inventory_id consultado al registro
        self.current_lookup = None  # RegistryLookup vigente (o None)
        self._history_by_dispatch = {}  # entrada de cola → renglón del historial

        self.print_thread = None
        self.selected_printer_name = None  # Inicializa la variable para almacenar el nombre de la impresora seleccionada
        self.is_paused = False  # Inicializa un atributo para llevar el seguimiento del estado de pausa
        self.slider_label_timer = QTimer(self)
        self.slider_label_timer.setInterval(2000)  # 2000 ms = 2 s
        self.slider_label_timer.setSingleShot(True)
        self.updating_copies = False  # Flag para controlar la recursión entre métodos
        self.updating_zpl = False  # Flag para controlar la recursión entre métodos
        self.updating_zpl_by_api = False  # Flag para controlar la recursión entre metodo
        self.init_ui()
        self.loadSettings()
        self.connect_buttons()

        self.slider_label_timer.timeout.connect(self.slider_label_frame.hide)
        self.slider_label_timer.timeout.connect(self.slider_label.hide)
        self.slider_label_timer.timeout.connect(self.saveSliderValue)

        self.delay_update_timer = QTimer(self)
        self.delay_update_timer.setInterval(700)  # 700 ms de retardo
        self.delay_update_timer.setSingleShot(True)
        self.delay_update_timer.timeout.connect(self.apply_delay_change_arrows)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.clear_status_message)

        self.space_press_timer = QTimer(self)
        self.space_press_timer.setInterval(240)  # 400 ms para la detección de doble clic
        self.space_press_timer.setSingleShot(True)
        self.space_press_timer.timeout.connect(self.handle_single_space_press)
        self.space_press_count = 0

        # Creamos el shortcut Ctrl+H
        self.shortcut_hide = QShortcut(QKeySequence("Ctrl+H"), self)
        self.shortcut_hide.setContext(Qt.ApplicationShortcut)
        self.shortcut_hide.activated.connect(self.toggle_emergent_windows)

        # Creamos el shortcut Ctrl+G
        self.shortcut_clear_focus = QShortcut(QKeySequence("Ctrl+G"), self)
        self.shortcut_clear_focus.setContext(Qt.ApplicationShortcut)
        self.shortcut_clear_focus.activated.connect(self.clear_focus)

        # Ctrl+F: foco directo a la barra de búsqueda (listo para escanear)
        self.shortcut_focus_search = QShortcut(QKeySequence("Ctrl+F"), self)
        self.shortcut_focus_search.setContext(Qt.ApplicationShortcut)
        self.shortcut_focus_search.activated.connect(self.focus_search_bar)

        # Ctrl+J: historial de impresiones de la sesión
        self.shortcut_history = QShortcut(QKeySequence("Ctrl+J"), self)
        self.shortcut_history.setContext(Qt.ApplicationShortcut)
        self.shortcut_history.activated.connect(lambda: self.history_window.toggle())

        # Ctrl+D: estado del sistema (salud + bitácora)
        self.shortcut_health = QShortcut(QKeySequence("Ctrl+D"), self)
        self.shortcut_health.setContext(Qt.ApplicationShortcut)
        self.shortcut_health.activated.connect(lambda: self.health_window.toggle())

        # Ctrl+R: reimprimir lo último impreso
        self.shortcut_reprint = QShortcut(QKeySequence("Ctrl+R"), self)
        self.shortcut_reprint.setContext(Qt.ApplicationShortcut)
        self.shortcut_reprint.activated.connect(self.reprint_last)

        # Ctrl+P: pendientes del registro Full abierto
        self.shortcut_pending = QShortcut(QKeySequence("Ctrl+P"), self)
        self.shortcut_pending.setContext(Qt.ApplicationShortcut)
        self.shortcut_pending.activated.connect(lambda: self.pending_window.toggle())

        # Ctrl+B: búsqueda global de publicaciones
        self.shortcut_search_global = QShortcut(QKeySequence("Ctrl+B"), self)
        self.shortcut_search_global.setContext(Qt.ApplicationShortcut)
        self.shortcut_search_global.activated.connect(lambda: self.search_window.toggle())

        # F1: atajos de teclado documentados
        self.shortcut_help = QShortcut(QKeySequence("F1"), self)
        self.shortcut_help.setContext(Qt.ApplicationShortcut)
        self.shortcut_help.activated.connect(lambda: self.shortcuts_dialog.toggle())

        # F-TAGGER-POT — self-test al arrancar + chequeo periódico ligero.
        # Todo corre en el pool: el hilo de UI y el de impresión no se tocan.
        self._health_in_flight = False
        self._selftest_pending = True  # el PRIMER reporte avisa problemas en el status
        self.health_timer = QTimer(self)
        self.health_timer.setInterval(60_000)
        self.health_timer.timeout.connect(self.run_health_check)
        self.health_timer.start()
        QTimer.singleShot(800, self.run_health_check)

        # F-TAGGER-POT — indicadores de productividad y progreso del registro.
        self.activity = ActivityTracker(settings=self.settings)
        self.registry_progress = None  # RegistryProgress vigente (o None)
        self._job_prev_remaining = None  # etiquetas restantes del trabajo en curso
        self._job_registry = (None, None)  # (registry_id, nombre) del trabajo en curso
        # Sondeo del resumen del registro (contrato propuesto): si el API aún
        # no lo publica, el primer intento lo detecta y el timer se apaga solo.
        self._summary_available = None  # None = sin probar, True/False tras el primer intento
        self._summary_in_flight = False
        self.summary_timer = QTimer(self)
        self.summary_timer.setInterval(60_000)
        self.summary_timer.timeout.connect(self.poll_registry_summary)
        self.summary_timer.start()
        QTimer.singleShot(2_000, self.poll_registry_summary)
        # Refresco silencioso del lookup del código en pantalla (otro
        # colaborador pudo surtir/confirmar la fila mientras tanto).
        self.lookup_poll_timer = QTimer(self)
        self.lookup_poll_timer.setInterval(60_000)
        self.lookup_poll_timer.timeout.connect(self.poll_current_lookup)
        self.lookup_poll_timer.start()
        self.refresh_dashboard_metrics()

        # F-FULL-OPS — cola de envío del etiquetado al registro (con reintentos;
        # persiste en QSettings: lo pendiente sobrevive reinicios de la app).
        self.labeled_dispatcher = LabeledDispatcher(self.api, settings=self.settings, parent=self, threadpool=self.threadpool)
        self.labeled_dispatcher.queue_changed.connect(self.handle_labeled_queue_changed)
        self.labeled_dispatcher.delivered.connect(self.handle_labeled_delivered)
        self.labeled_dispatcher.failed.connect(self.handle_labeled_failed)
        self.labeled_dispatcher.retry_scheduled.connect(self.handle_labeled_retry_scheduled)
        self.handle_labeled_queue_changed(self.labeled_dispatcher.pending_count())

    def apply_new_delay(self):
        # Aplica el nuevo delay al hilo de impresión
        new_delay = self.delay_slider.value()
        if self.print_thread is not None:
            self.print_thread.set_delay(new_delay)

    def loadSettings(self):
        # Cargar el nombre de la impresora seleccionada
        printer_name = self.settings.value("printer_name", "")
        index = self.printer_selector.findText(printer_name)
        if index != -1:
            self.printer_selector.setCurrentIndex(index)

        # Cargar el último valor del delay slider
        delay_value = self.settings.value("delay_value", 25, type=int)
        self.delay_slider.setValue(delay_value)

    def saveSliderValue(self):
        self.settings.setValue("delay_value", self.delay_slider.value())

    def show_error_message(self, message):
        QMessageBox.critical(self, "Error", message)

    def show_loading_overlay(self):
        """Muestra un overlay translúcido con un spinner en el centro."""
        # num_relations = 1
        # total_qty = 4
        # text_html = f"<b style='font-size:13pt'>{num_relations}</b>"
        # f" {'Relación' if num_relations == 1 else 'Relaciones'} | "
        # f"<b style='font-size:13pt'>{total_qty}</b> {'Unidad' if total_qty == 1 else 'Unidades'}"
        # show_message_overlay(
        #     text=text_html,
        #     parent=self,
        #     bg_color="#00000088",  # algo semitransparente
        #     text_color="#FFFFFF",
        #     font_size=20,
        #     width=500,
        #     height=300,
        #     duration=5000,  # se oculta en 5s
        #     is_html=True,
        # )
        # return

        if self.loading_overlay is not None:
            return  # Ya está mostrado

        # 1) Crear el overlay "flotante" encima de MainWindow
        self.loading_overlay = QFrame(self)
        self.loading_overlay.setStyleSheet("background-color: rgba(0, 0, 0, 125);")  # ~50% opacidad
        self.loading_overlay.setGeometry(self.rect())  # Cubre toda la ventana

        # 2) Crear un layout para centrar el spinner
        layout = QVBoxLayout(self.loading_overlay)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignCenter)

        # 3) Crear un QLabel con el QMovie (spinner.gif)
        self.spinner_label = QLabel()
        self.spinner_label.setStyleSheet("background-color: transparent; border: none;")
        # self.spinner_label.setAttribute(Qt.WA_TranslucentBackground)
        spinner_path = os.fspath(BASE_ASSETS_PATH / "icons" / "spinner_overlay.gif")
        self.spinner_movie = QMovie(spinner_path)
        self.spinner_movie.setScaledSize(QSize(180, 180))
        self.spinner_label.setMovie(self.spinner_movie)

        layout.addWidget(self.spinner_label, alignment=Qt.AlignCenter)

        # Mostrar
        self.loading_overlay.show()
        self.spinner_movie.start()

    def hide_loading_overlay(self):
        """Oculta el overlay con el spinner."""
        if self.loading_overlay is not None:
            self.loading_overlay.hide()
            self.spinner_movie.stop()
            self.loading_overlay = None

    def init_ui(self):
        """
        Configura la interfaz de usuario de la ventana principal.
        """
        fonts = FontManager.get_fonts()
        robotoBoldFont = None
        robotoRegularFont = None
        digitalBoldFont = None
        mystericFont = None
        if fonts and "robotoBoldFont" in fonts:
            robotoBoldFont = fonts["robotoBoldFont"]
        if fonts and "robotoRegularFont" in fonts:
            robotoRegularFont = fonts["robotoRegularFont"]
        if fonts and "digitalBoldFont" in fonts:
            digitalBoldFont = fonts["digitalBoldFont"]
        if fonts and "mystericFont" in fonts:
            mystericFont = fonts["mystericFont"]

        self.setWindowTitle("Tecneu - Tagger")
        self.setGeometry(800, 100, 850, 400)  # x, y, width, height

        # Establecer el tamaño mínimo de la ventana
        self.setMinimumSize(850, 400)

        # self.setStyleSheet("background-color: lightblue;")

        main_layout = QHBoxLayout()  # Usar QHBoxLayout para dividir la ventana
        control_layout = QVBoxLayout()

        # Define un nuevo widget para la vista previa de etiquetas
        self.labelViewer = LabelViewer()
        control_layout.addWidget(self.labelViewer)

        # Configuración del QSlider para el retraso
        self.delay_slider_layout = QHBoxLayout()
        self.delay_slider = QSlider(Qt.Horizontal)
        self.delay_slider.setMinimum(1)
        self.delay_slider.setMaximum(MAX_DELAY)
        self.delay_slider.setValue(round(MAX_DELAY / 2))  # Valor predeterminado
        self.delay_slider.setTickInterval(1)
        self.delay_slider.setTickPosition(QSlider.TicksBelow)
        self.delay_slider.valueChanged.connect(self.update_slider_label)
        self.delay_slider.sliderReleased.connect(self.apply_delay_change)

        self.delay_slider.setStyleSheet(
            """
            QSlider::groove:horizontal {
                border: 1px solid #bbb;
                background: white;
                height: 6px;
                border-radius: 4px;
            }
            QSlider::handle:horizontal {
                background: #51acff;
                border: 6px solid #6b6b6b;
                width: 16px;
                height: 16px;
                margin: -6px 0px;
                border-radius: 9px;
            }
            QSlider::handle:horizontal:hover {
                border: 2px solid #6b6b6b;
                width: 22px;
                height: 22px;
                border-radius: 8px;
            }
            QSlider::handle:horizontal:pressed {
                border: 8px solid #6b6b6b;
                width: 8px;
                height: 8px;
                border-radius: 9px;
            }
            QSlider::sub-page:horizontal {
                /* background: transparent;
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #66e, stop:1 #bbf);
                background: qlineargradient(x1: 0, y1: 0.2, x2: 1, y2: 1, stop: 0 #bbf, stop: 1 #55f); */
                background: #51acff;
                border: none;
                height: 6px;
                border-radius: 4px;
            }
            QSlider::add-page:horizontal {
                background: transparent;
                border: none;
                height: 6px;
                border-radius: 4px;
            }
        """
        )

        # Icono de tortuga para el lado lento
        self.turtle_icon_label = QLabel()
        turtle_pixmap = QPixmap(os.fspath(BASE_ASSETS_PATH / "icons" / "turtle-du.svg")).scaled(35, 35, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.turtle_icon_label.setPixmap(turtle_pixmap)
        self.delay_slider_layout.addWidget(self.turtle_icon_label)

        self.delay_slider_layout.addWidget(self.delay_slider)

        # Icono de conejo para el lado rápido
        self.rabbit_icon_label = QLabel()
        rabbit_pixmap = QPixmap(os.fspath(BASE_ASSETS_PATH / "icons" / "rabbit-running-du.svg")).scaled(35, 35, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.rabbit_icon_label.setPixmap(rabbit_pixmap)
        self.delay_slider_layout.addWidget(self.rabbit_icon_label)

        self.slider_label_frame = QFrame(self)
        # border: 1px solid gray;
        self.slider_label_frame.setStyleSheet(
            """
            background-color: white;
            border: 1px solid gray;
            border-radius: 5px;
            padding: 0px;
            margin: 0px;
        """
        )
        self.slider_label_frame.setLayout(QVBoxLayout())
        self.slider_label_frame.layout().setContentsMargins(0, 0, 0, 0)
        self.slider_label_frame.layout().setAlignment(Qt.AlignCenter)
        self.slider_label_frame.setFixedSize(26, 24)
        self.slider_label_frame.raise_()  # Asegura que el frame del slider esté siempre en primer plano

        # Asegúrate de llamar a self.raise_slider_labels() después de cualquier operación que afecte la visibilidad
        self.labelViewer.imageLoaded.connect(self.raise_slider_labels)  # Suponiendo que imageLoaded es una señal emitida después de cargar la imagen

        # Slider label setup
        self.slider_label = QLabel(self.slider_label_frame)
        if robotoRegularFont:
            self.slider_label.setFont(robotoRegularFont)
        self.slider_label.setStyleSheet(
            """
            background-color: transparent;
            border: none;
            padding: 0px;
            margin: 0px;
        """
        )
        self.slider_label.setAlignment(Qt.AlignCenter)
        self.slider_label.setWordWrap(True)  # Enable word wrapping
        self.slider_label_frame.layout().addWidget(self.slider_label)

        shadow_effect = QGraphicsDropShadowEffect()
        shadow_effect.setBlurRadius(5)
        shadow_effect.setColor(QColor(0, 0, 0, 60))
        shadow_effect.setOffset(2, 2)
        self.slider_label_frame.setGraphicsEffect(shadow_effect)

        # Asegúrate de que el frame esté oculto inicialmente
        self.slider_label_frame.hide()

        control_layout.addLayout(self.delay_slider_layout)

        # Layout horizontal que contendrá dos contenedores verticales
        buttons_and_counter_layout = QHBoxLayout()

        # Contenedor y layout para los botones
        buttons_layout = QVBoxLayout()
        buttons_layout.setAlignment(Qt.AlignTop)
        buttons_frame = QFrame()
        buttons_frame.setLayout(buttons_layout)
        buttons_frame.setMinimumWidth(200)
        buttons_frame.setMaximumWidth(250)

        entry_frame = QFrame()
        entry_layout = QHBoxLayout(entry_frame)
        entry_layout.setContentsMargins(0, 0, 0, 0)
        entry_layout.setSpacing(0)

        self.copies_entry = SpinBoxWidget(entry_frame)
        # self.copies_entry.setPlaceholderText("Número de copias")
        # self.copies_entry.textChanged.connect(self.update_zpl_from_copies)
        self.copies_entry.valueChanged.connect(self.update_zpl_from_copies)

        # Contenedor para los botones
        button_container = QVBoxLayout()
        button_container.setSpacing(0)  # Eliminar espacio entre los botones
        entry_layout.addWidget(self.copies_entry)
        entry_layout.addLayout(button_container)
        buttons_layout.addWidget(entry_frame)

        self.control_button = QPushButton("Iniciar Impresión")
        self.control_button.clicked.connect(self.control_printing)
        if robotoBoldFont:
            self.control_button.setFont(robotoBoldFont)
        buttons_layout.addWidget(self.control_button)

        self.stop_button = QPushButton("Detener")
        self.stop_button.clicked.connect(self.stop_printing)
        if robotoBoldFont:
            self.stop_button.setFont(robotoBoldFont)
        buttons_layout.addWidget(self.stop_button)
        # Inicialmente, el botón de pausa está deshabilitado
        self.stop_button.setEnabled(False)

        # Contenedor y layout para el contador de etiquetas
        counter_frame = QFrame()
        counter_frame.setStyleSheet("background-color: #444; border: 1px solid black;")
        counter_frame.setMinimumWidth(150)
        counter_frame.setMaximumWidth(200)
        counter_layout = QVBoxLayout(counter_frame)
        counter_layout.setAlignment(Qt.AlignCenter)

        # Label para el título del contador
        self.title_label = QLabel("Etiquetas restantes:")
        self.title_label.setStyleSheet("color: white;")
        counter_layout.addWidget(self.title_label)

        # Label para el número del contador
        self.count_label = QLabel("0")
        if robotoBoldFont:
            self.count_label.setFont(digitalBoldFont)
        self.count_label.setStyleSheet("color: yellow; font-size: 65px;")
        self.count_label.setAlignment(Qt.AlignRight)
        counter_layout.addWidget(self.count_label)

        # Agregar un espacio flexible para alinear los elementos a la derecha si alcanzan el ancho máximo
        spacer = QSpacerItem(40, 20, QSizePolicy.Expanding, QSizePolicy.Minimum)
        buttons_and_counter_layout.addSpacerItem(spacer)

        # Añadir los dos contenedores al layout horizontal
        buttons_and_counter_layout.addWidget(counter_frame, stretch=1)
        buttons_and_counter_layout.addWidget(buttons_frame, stretch=1)

        # Agregar el layout horizontal al control_layout
        control_layout.addLayout(buttons_and_counter_layout)

        self.status_label = QLabel("")
        if mystericFont:
            self.status_label.setFont(mystericFont)
        self.status_label.setStyleSheet("color: #F27405; font-size: 17px;")
        control_layout.addWidget(self.status_label)

        # F-FULL-OPS — aviso VISIBLE de etiquetados en cola (sin conexión):
        # la impresión nunca espera al registro; lo pendiente se reenvía solo.
        self.queue_frame = QFrame()
        self.queue_frame.setStyleSheet(
            """
            QFrame { background-color: #FDF6EC; border: 1px solid #EACB8F; border-radius: 6px; }
            QLabel { border: none; background-color: transparent; color: #B26A00; font-size: 9pt; }
            """
        )
        queue_layout = QHBoxLayout(self.queue_frame)
        queue_layout.setContentsMargins(8, 3, 8, 3)
        queue_layout.setSpacing(8)
        self.queue_label = QLabel("")
        queue_layout.addWidget(self.queue_label, stretch=1)
        self.queue_retry_button = QPushButton("Reenviar ahora")
        self.queue_retry_button.setFixedHeight(22)
        self.queue_retry_button.setStyleSheet("QPushButton {padding: 1px 10px; font-size: 8pt;}")
        self.queue_retry_button.clicked.connect(lambda: self.labeled_dispatcher.flush())
        queue_layout.addWidget(self.queue_retry_button)
        self.queue_frame.hide()
        control_layout.addWidget(self.queue_frame)

        # Layout para QTextEdit y el botón de borrar
        zpl_layout = QVBoxLayout()

        # Layout para el Search Bar
        search_layout = QHBoxLayout()
        # Campo de búsqueda
        self.search_bar = CustomSearchBar()
        self.search_bar.setPlaceholderText("Buscar por Inventory_id...")
        self.search_bar.setFixedHeight(30)
        self.search_bar.returnPressed.connect(self.execute_search)  # Buscar al presionar Enter
        # Conectamos la señal 'pasted' al método 'execute_search'
        self.search_bar.paste_event_filter.pasted.connect(self.execute_search)

        # Botón de búsqueda con icono de lupa
        self.search_button = QPushButton()
        search_icon = QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "search.svg"))  # Asegúrate de tener el ícono
        self.search_button.setIcon(search_icon)
        self.search_button.setFixedSize(30, 30)
        self.search_button.clicked.connect(self.execute_search)  # Buscar al hacer clic en la lupa

        # Creación del menú desplegable para las impresoras
        self.label_size_selector = CustomComboBox()
        self.label_size_selector.setMinimumSize(70, 30)
        self.label_size_selector.setMaximumWidth(200)
        self.label_size_selector.setStyleSheet(
            """
        QListView::item{
            padding: 5px 10px;
        }
        """
        )

        self.label_size_selector.currentIndexChanged.connect(self.update_label_size_icon)
        model = QStandardItemModel()

        # Crea el ítem "Seleccione una impresora" y hazlo no seleccionable
        defaultItem = QStandardItem(
            QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "badge_blue_check.svg")),
            "Seleccione un tamaño",
        )  # Texto que se muestra
        defaultItem.setData("", Qt.UserRole)  # Valor asociado
        defaultItem.setEnabled(False)  # Hace que el ítem sea no seleccionable
        model = QStandardItemModel()
        model.appendRow(defaultItem)

        # Filtra y agrega los nombres de las impresoras al menú desplegable
        # Poblar QComboBox con los datos
        # El 'title' se muestra al usuario y 'value' lo almacenamos como userData
        for size_item in LABEL_SIZES:
            qitem = QStandardItem()
            # El texto que se muestra al usuario
            qitem.setData(size_item["title"], Qt.DisplayRole)
            # El valor "oculto" (equivalente a userData)
            qitem.setData(size_item["value"], Qt.UserRole)

            model.appendRow(qitem)

        self.label_size_selector.setModel(model)
        self.label_size_selector.setCurrentIndex(1)  # Establece el primer tamaño como el valor por defecto
        # Asegúrate de que "Seleccione una impresora" no sea seleccionable después de la inicialización
        self.label_size_selector.model().item(0).setEnabled(False)

        self.label_size_selector.currentIndexChanged.connect(self.on_label_size_changed)

        # Botón para pegar del portapapeles
        self.paste_search_button = QPushButton()
        paste_icon = QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "paste.svg"))
        self.paste_search_button.setIcon(paste_icon)
        self.paste_search_button.setFixedSize(30, 30)
        self.paste_search_button.clicked.connect(self.paste_and_search)  # Buscar al pegar

        # Añadir widgets al layout del Search Bar
        search_layout.addWidget(self.search_bar)
        search_layout.addWidget(self.search_button)
        search_layout.addWidget(self.paste_search_button)
        search_layout.addWidget(self.label_size_selector)

        zpl_layout.addLayout(search_layout)

        # F-FULL-OPS — panel de datos de la publicación escaneada (título
        # completo, estado, variante, relaciones y ubicaciones).
        self.item_info_panel = ItemInfoPanel()
        zpl_layout.addWidget(self.item_info_panel)

        # F-FULL-OPS — franja del registro Full: plan de la fila al escanear,
        # selector cuando el código tiene varias líneas y errores humanos.
        self.registry_panel = FullRegistryPanel()
        self.registry_panel.retry_requested.connect(lambda code: self.refresh_registry_lookup(code, force=True))
        zpl_layout.addWidget(self.registry_panel)

        self.zpl_textedit = CustomTextEdit()
        self.zpl_textedit.setPlaceholderText("Ingrese el ZPL aquí...")
        self.zpl_textedit.textChangedDelayed.connect(self.validate_and_update_copies_from_zpl)
        self.zpl_textedit.textPasted.connect(lambda: self.search_bar.setText(""))  # Conectar la señal al método adecuado
        zpl_layout.addWidget(self.zpl_textedit)

        # Configurar botones para el ZPL input/impresora
        zpl_buttons_layout = QHBoxLayout()
        # Creación del menú desplegable para las impresoras
        self.printer_selector = CustomComboBox()
        self.printer_selector.setMinimumHeight(30)
        self.printer_selector.setStyleSheet(
            """
        QListView::item{
            padding: 5px 10px;
        }
        """
        )

        self.printer_selector.currentIndexChanged.connect(self.update_printer_icon)
        model = QStandardItemModel()

        # Crea el ítem "Seleccione una impresora" y hazlo no seleccionable
        defaultItem = QStandardItem(
            QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "printer.svg")),
            "Seleccione una impresora",
        )
        defaultItem.setEnabled(False)  # Hace que el ítem sea no seleccionable
        model.appendRow(defaultItem)

        # Filtra y agrega los nombres de las impresoras al menú desplegable
        for printer in json_printers:
            if printer["EnableBIDI"] and printer["IsThermal"]:
                item = QStandardItem(printer["Name"])
                model.appendRow(item)

        self.printer_selector.setModel(model)
        self.printer_selector.setCurrentIndex(0)  # Establece "Seleccione una impresora" como el valor por defecto
        # Asegúrate de que "Seleccione una impresora" no sea seleccionable después de la inicialización
        self.printer_selector.model().item(0).setEnabled(False)

        self.printer_selector.currentTextChanged.connect(self.on_printer_selected)  # Conectar la señal al método
        zpl_buttons_layout.addWidget(self.printer_selector)

        # Botón para borrar el contenido de QTextEdit
        self.clear_zpl_button = QPushButton("Borrar ZPL")
        # Establecer el ícono en el botón
        self.clear_zpl_button.setIcon(QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "delete-left.svg")))
        self.clear_zpl_button.setStyleSheet(
            """
            QPushButton {
                text-align: left;
                padding: 5px 10px;
            }
            QPushButton::icon {
                position: absolute;
                left: 50px;  /* Alinear el ícono a la derecha */
            }
        """
        )
        # Establecer el tamaño del ícono (opcional)
        self.clear_zpl_button.setIconSize(QSize(20, 20))
        self.clear_zpl_button.clicked.connect(lambda: self.reset_all(True))
        zpl_buttons_layout.addWidget(self.clear_zpl_button)

        # Botón para pegar desde el portapapeles
        self.paste_zpl_button = QPushButton()
        self.paste_zpl_button.setIcon(QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "paste.svg")))
        self.paste_zpl_button.setStyleSheet(
            """
            QPushButton {
                padding: 5px;
                icon-size: 20px;
            }
        """
        )
        self.paste_zpl_button.clicked.connect(self.paste_from_clipboard)
        zpl_buttons_layout.addWidget(self.paste_zpl_button)

        # Creamos un contenedor QWidget con un layout vertical
        toggle_widget = QWidget()
        toggle_layout = QVBoxLayout(toggle_widget)
        toggle_layout.setContentsMargins(0, 0, 0, 0)
        toggle_layout.setSpacing(0)

        # 2) Ajustamos las restricciones de tamaño del contenedor
        toggle_widget.setMaximumHeight(40)  # altura máxima 30px
        toggle_widget.setMinimumWidth(75)  # ancho mínimo 60px

        # 3) Creamos el ToggleSwitch y el QLabel
        self.toggle_button = ToggleSwitch(width=54, height=22, checked=True)
        self.toggle_label = QLabel("Fijar ventana")  # Estado inicial (OFF)
        font = self.toggle_label.font()
        font.setPointSize(8)  # tamaño de letra más pequeño
        self.toggle_label.setFont(font)

        # 4) Ajustamos el modo de “encogimiento/expansión” de cada widget
        #    para que puedan adaptarse al contenedor
        self.toggle_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.toggle_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # 5) Añadimos los widgets al layout, centrados
        toggle_layout.addWidget(self.toggle_button, 0, Qt.AlignCenter)
        toggle_layout.addWidget(self.toggle_label, 0, Qt.AlignCenter)

        # 6) Conectamos la señal del toggle a la lógica “Always On Top”
        self.toggle_button.toggled.connect(self.toggle_always_on_top)

        # 7) Finalmente, insertamos el 'toggle_widget' en tu layout principal
        zpl_buttons_layout.addWidget(toggle_widget)

        zpl_layout.addLayout(zpl_buttons_layout)

        # Agregar los layouts al layout principal
        main_layout.addLayout(control_layout)
        main_layout.addLayout(zpl_layout)  # Añadir el layout de ZPL al layout principal

        self.carousel = ImageCarousel(self)
        self.relationships_window = ItemRelationshipsWindow(self)
        self.history_window = SessionHistoryWindow(self)

        # F-TAGGER-POT — Estado del sistema (salud + bitácora) y franja
        # inferior siempre visible con el semáforo y los indicadores.
        self.health_window = HealthWindow(install_log_buffer(), self)
        self.health_window.selftest_requested.connect(self.run_health_check)
        self.dashboard_strip = DashboardStrip()
        self.dashboard_strip.diagnostics_requested.connect(lambda: self.health_window.toggle())

        # F-TAGGER-POT — utilidades: reimpresión desde el historial, pendientes
        # del registro, búsqueda global y atajos documentados.
        self.history_window.reprint_requested.connect(self.load_zpl_for_reprint)
        self.pending_window = PendingRowsWindow(self)
        self.pending_window.refresh_requested.connect(self.refresh_pending_rows)
        self.pending_window.code_activated.connect(self.open_code_from_tool)
        self.search_window = GlobalSearchWindow(self)
        self.search_window.search_requested.connect(self.run_global_search)
        self.search_window.code_activated.connect(self.open_code_from_tool)
        self.shortcuts_dialog = ShortcutsDialog(self)
        self._last_print = None  # {"zpl", "copies"} de la última impresión lanzada

        outer_layout = QVBoxLayout()
        outer_layout.setContentsMargins(9, 9, 9, 9)
        outer_layout.addLayout(main_layout, stretch=1)
        outer_layout.addWidget(self.dashboard_strip)
        self.setLayout(outer_layout)

        # Instancias QMediaPlayer para reproducir mp3
        self.open_sound_player = QMediaPlayer()
        self.close_sound_player = QMediaPlayer()

        # Asignar la fuente al QMediaPlayer
        self.open_sound_player.setMedia(QMediaContent(QUrl.fromLocalFile(os.fspath(BASE_ASSETS_PATH / "sounds" / "open_menu.mp3"))))
        self.close_sound_player.setMedia(QMediaContent(QUrl.fromLocalFile(os.fspath(BASE_ASSETS_PATH / "sounds" / "close_menu.mp3"))))

        # 4) Si el toggle inicia en True, forzamos la ejecución de 'toggle_always_on_top(True)'
        if self.toggle_button.isChecked():
            self.toggle_always_on_top(True, False)

    def reset_all(self, include_search_bar=True, include_zpl_textedit=True):
        self.carousel.hide_carousel()
        self.relationships_window.hide_relationships()
        self.labelViewer.clear_preview()
        self.item_info_panel.clear()
        if include_zpl_textedit:
            self.zpl_textedit.clear()
        if include_search_bar:
            self.search_bar.clear()

    def execute_search(self, custom_search_text=None, copies_str="0"):
        # Difiere la búsqueda al loop de eventos para NO ejecutarla dentro del
        # manejo de un mensaje de input síncrono de Windows. Dispararla con Enter
        # corría código que hace llamadas COM (QtMultimedia / red) en ese
        # contexto, lanzando RPC_E_CANTCALLOUT_ININPUTSYNCCALL (0x8001010d) y
        # cerrando la app. Con singleShot(0) corre justo después, ya fuera del
        # input. (Disparada por timer no crashea; por tecla, sí.)
        QTimer.singleShot(0, lambda: self._execute_search_impl(custom_search_text, copies_str))

    def _execute_search_impl(self, custom_search_text=None, copies_str="0"):
        """Executes a search using the text from the search bar."""
        search_text = custom_search_text or self.search_bar.text().strip()
        if not search_text and not custom_search_text:
            self.set_status_message(
                "Por favor ingresa un ID o código para buscar.",
                duration=5,
                countdown=True,
                color="#BD2A2E",
            )
            return

        self.copies_entry.setValue("0")

        index = self.label_size_selector.currentIndex()
        label_size = self.label_size_selector.itemData(index, Qt.UserRole)
        query_params = {
            "label_size": label_size,
            "qty": copies_str,
        }

        self.reset_all(False)

        # F-FULL-OPS — en paralelo a la ficha, consulta el registro Full si el
        # texto tiene formato de inventory_id (la búsqueda por _id no aplica).
        self.refresh_registry_lookup(search_text)

        # 1) Muestra overlay + spinner
        self.show_loading_overlay()

        # 2) Crea el worker
        worker = SearchWorker(self.api, search_text, query_params)

        # 3) Conecta la señal finished a la función que procesa el resultado
        worker.signals.finished.connect(self.handle_search_result)

        # 4) Inicia el worker en el pool
        self.threadpool.start(worker)

    def handle_search_result(self, item):
        """Se llama cuando la tarea en segundo plano termina."""
        # Oculta el overlay
        self.hide_loading_overlay()

        if item and "label" in item:
            # 1) Guardamos el item por si luego lo usamos
            self.latest_item_data = item
            # 2) Activamos el flag para indicar que vamos a cambiar 'zpl_textedit' desde el código
            self.updating_zpl_from_result = True

            # 3) Este setPlainText dispara textChanged, por lo que
            #    en validate_and_update_copies_from_zpl podemos saber
            #    que NO debe volver a llamar a la API, sino usar 'latest_item_data'
            self.zpl_textedit.setPlainText(item["label"])  # Pega el ZPL en el campo
            self.latest_item_data = item  # Guarda la respuesta completa para otras funciones
            self.set_status_message("Etiqueta cargada correctamente.", duration=3, color="#28A745")
        else:
            self.set_status_message(
                "No se encontró ningún resultado.",
                duration=5,
                countdown=True,
                color="#BD2A2E",
            )

    def paste_and_search(self):
        """Pega el contenido del portapapeles y ejecuta la búsqueda."""
        clipboard_text = QApplication.clipboard().text().strip().strip('"')
        # print(f"====================================> {clipboard_text}")
        if clipboard_text:
            self.search_bar.setText(clipboard_text)
            self.execute_search()
        else:
            self.set_status_message(
                "El portapapeles está vacío.",
                duration=5,
                countdown=True,
                color="#BD2A2E",
            )

    # Asegúrate de llamar a esta función después de operaciones que cambian la visibilidad o el orden de los widgets
    def raise_slider_labels(self):
        self.slider_label_frame.raise_()  # Vuelve a poner el frame del slider en primer plano
        if self.slider_label.isVisible():
            self.slider_label.raise_()  # También maneja la etiqueta del slider si es necesario

    def connect_buttons(self):
        # Conecta todos los botones a la función que manejará el clic
        for button in self.findChildren(QPushButton):
            button.clicked.connect(self.handle_button_click)

        for slider in self.findChildren(QSlider):
            slider.sliderReleased.connect(self.handle_widget_interaction)

        for combo in self.findChildren(QComboBox):
            combo.currentIndexChanged.connect(self.handle_widget_interaction)

    #
    def handle_button_click(self):
        """
        Maneja el evento de clic en cualquier botón y limpia el foco.
        """
        self.clear_focus()

    def handle_widget_interaction(self):
        """
        Maneja la interacción con sliders y comboboxes, y limpia el foco.
        """
        self.clear_focus()

    def set_status_message(self, message, duration=None, countdown=False, color="#F27405"):
        """
        Establece un mensaje de estado con una duración opcional y cuenta regresiva.

        Args:
        message (str): El mensaje a mostrar.
        duration (int, optional): Duración en segundos para mostrar el mensaje. None para indefinido.
        countdown (bool, optional): Si es True, muestra la cuenta regresiva junto al mensaje.
        color (str, optional): Código de color para el mensaje.
        """
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {color}; font-size: 17px;")
        if duration:
            self.countdown = duration
            if countdown:
                self.status_label.setText(f"{message} ({self.countdown} s)")
            self.status_timer.start(1000)  # Cada segundo
        else:
            self.status_timer.stop()

    def clear_status_message(self):
        """
        Limpia el mensaje de estado y detiene el temporizador si no es indefinido.
        """
        if self.countdown > 1:
            self.countdown -= 1
            self.status_label.setText(f"{self.status_label.text().split('(')[0]}({self.countdown} s)")
        else:
            self.status_label.setText("")
            self.status_timer.stop()

    def paste_from_clipboard(self):
        self.search_bar.setText("")
        clipboard = QApplication.clipboard()
        # Elimina espacios en blanco y comillas dobles al principio y al final
        text = clipboard.text().strip().strip('"')
        if text == "":
            self.set_status_message("No hay texto para pegar.", duration=5, countdown=True, color="#BD2A2E")
            return

        self.zpl_textedit.setPlainText(text)  # Pegar como texto plano

    def update_printer_icon(self, index):
        # Eliminar el ícono de todos los ítems
        for i in range(self.printer_selector.count()):
            self.printer_selector.setItemIcon(i, QIcon())

        # Establecer el ícono solo en el ítem seleccionado
        if index != 0:  # Asumiendo que el índice 0 es "Seleccione una impresora"
            (self.printer_selector.setItemIcon(index, QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "printer.svg"))))

    def update_label_size_icon(self, index):
        # Eliminar el ícono de todos los ítems
        for i in range(self.label_size_selector.count()):
            self.label_size_selector.setItemIcon(i, QIcon())

        # Establecer el ícono solo en el ítem seleccionado
        if index != 0:  # Asumiendo que el índice 0 es "Seleccione una impresora"
            (self.label_size_selector.setItemIcon(index, QIcon(os.fspath(BASE_ASSETS_PATH / "icons" / "badge_blue_check.svg"))))

    def increment(self):
        self.copies_entry.incrementValue()

    def decrement(self):
        self.copies_entry.decrementValue()

    def apply_delay_change(self):
        """
        Aplica el nuevo delay al hilo de impresión.
        """
        if self.print_thread is not None:
            self.print_thread.apply_delay_change()

    def apply_delay_change_arrows(self):
        """
        Aplica el nuevo delay al hilo de impresión desde las flechas.
        """
        new_delay = self.delay_slider.value()
        if self.print_thread is not None:
            self.print_thread.set_delay(new_delay)
            self.print_thread.apply_delay_change()

    # Modificar update_slider_label para ajustar la posición del frame
    def update_slider_label(self, value):
        # Actualiza el delay en el hilo de impresión en tiempo real
        if self.print_thread is not None:
            self.print_thread.set_delay(value)

        self.slider_label.setText(str(value))
        slider_pos = self.delay_slider.pos()
        slider_length = self.delay_slider.width()
        slider_value = (value - self.delay_slider.minimum()) / (self.delay_slider.maximum() - self.delay_slider.minimum())
        slider_offset = int(slider_length * slider_value - self.slider_label_frame.width() / 2)
        self.slider_label_frame.move(slider_pos.x() + slider_offset, slider_pos.y() - 40)
        self.slider_label_frame.show()
        self.slider_label.show()

        # Reinicia el temporizador cada vez que el valor del slider cambia
        self.slider_label_timer.stop()
        self.slider_label_timer.start(2000)  # Asumiendo que slider_label_timer ya está configurado

    def validate_and_update_copies_from_zpl(self):
        if self.updating_zpl:  # Evita la recursión si update_zpl_from_copies ya está en proceso
            return

        self.updating_copies = True

        zpl_text = self.zpl_textedit.toPlainText().strip()

        if self.print_thread:
            self.print_thread.set_zpl(zpl_text)

        if self.updating_zpl_by_api:
            self.updating_zpl_by_api = False
            return

        # 1) Detectar si este cambio viene de handle_search_result
        if self.updating_zpl_from_result:
            # a) Desactivamos el flag
            self.updating_zpl_from_result = False
            if self.latest_item_data:
                # b) Tenemos 'item' en self.latest_item_data.
                item = self.latest_item_data

                # c) Parseamos el ZPL para actualizar copias, preview, etc. (opcional)
                self.parse_zpl_and_update_ui(zpl_text)

                # d) Usamos el 'item' para, por ejemplo, mostrar imágenes, etc.
                self.use_item_data(item)
            self.last_inventory_id = self.extract_barcode(zpl_text)
            self.latest_item_data = None
            self.updating_copies = False
            return

        # 2) Caso normal: el texto lo cambió el usuario
        #    Validamos y, si es válido, o si necesitamos más datos del API,
        #    podemos llamar a otro Worker. Aquí lo encapsulamos en un método aparte:
        self.process_zpl_text_and_call_api_if_needed(zpl_text)

        self.last_inventory_id = self.extract_barcode(zpl_text)

        self.updating_copies = False

    def parse_zpl_and_update_ui(self, zpl_text):
        """
        Ejemplo de parsing de ^PQ en el ZPL para actualizar self.copies_entry
        y quizá la vista previa local (si la tienes).
        """
        is_valid_zpl = self.is_valid_zpl(zpl_text)

        if not zpl_text or not is_valid_zpl:
            self.copies_entry.setValue("")
            if zpl_text and not is_valid_zpl:
                self.set_status_message(
                    "ZPL ingresado no es valido",
                    duration=5,
                    countdown=True,
                    color="#BD2A2E",
                )
            self.labelViewer.clear_preview()
            self.updating_copies = False
            return

        # En este punto, el ZPL es válido. Extraemos ^PQ y el barcode
        pq_index = zpl_text.find("^PQ")
        if pq_index != -1:
            # Encuentra el número de copias en el ZPL
            start_index = pq_index + 3
            end_index = zpl_text.find(",", start_index)

            if end_index == -1:
                end_index = len(zpl_text)

            copies_str = zpl_text[start_index:end_index]
            if copies_str.isdigit():
                self.copies_entry.setValue(copies_str)

            # Ajusta el ZPL para previsualizar con 1 copia
            new_zpl_text = zpl_text[:start_index] + "1,0,1,Y^XZ"
            self.labelViewer.preview_label(new_zpl_text)

    def use_item_data(self, item):
        """
        Maneja la información del 'item' obtenido. Por ejemplo,
        mostrar imágenes en un carrusel, actualizar la UI, etc.
        """
        if not item:
            return

        # F-FULL-OPS — panel de datos de la publicación (título completo,
        # estado, variante, relaciones y ubicaciones formateadas).
        self.item_info_panel.set_item(item, self.current_scan_code)

        if "pictures" in item:
            image_urls = [picture["url"] for picture in item.get("pictures", [])]
            if image_urls:
                self.carousel.set_images(image_urls)
                self.carousel.show_carousel(parent_geometry=self.geometry())
                self.set_status_message(f"Se encontraron {len(image_urls)} imágenes", duration=3, color="#28A745")
            else:
                self.set_status_message(
                    "No se encontraron imágenes del producto",
                    duration=5,
                    countdown=True,
                    color="#BD2A2E",
                )

        # Actualiza ZPL del TextEdit
        if "label" in item:
            self.updating_zpl_by_api = True
            self.zpl_textedit.setText(item["label"])

        # Extraemos 'tecneu_item_relationships'
        # Si hay relationships
        relationships = item.get("tecneu_item_relationships", [])
        if relationships:
            # 3) Cuando quieras mostrar un mensaje:
            num_relations = len(relationships)
            total_qty = sum(rel.get("quantity", 0) for rel in relationships)
            self.overlay_message.show_message(
                message=f"<b style='font-size:56pt'>{total_qty}</b> {'Unidad' if total_qty == 1 else 'Unidades'}"
                f"{f"<br><b style='font-size:36pt'>{num_relations}</b> {'Producto' if num_relations == 1 else 'Productos'}" if total_qty > 1 else ""}",
                width=400,
                height=200,
                duration=4000,  # se oculta tras 4s
                bg_color="rgba(4,118,217,0.9)",  # 90% opaco
                text_color="#FFFFFF",
                font_size=24,
                is_html=True,
            )
            self.relationships_window.set_relationships_data(relationships)
            self.relationships_window.show_relationships(parent_geometry=self.geometry())
            self.clear_focus()
        else:
            self.set_status_message(
                "No se encontraron relaciones del producto",
                duration=5,
                countdown=True,
                color="#BD2A2E",
            )
            # self.relationships_window.hide_relationships()

    def process_zpl_text_and_call_api_if_needed(self, zpl_text):
        """
        Si el ZPL está bien formado y necesitamos más datos del API,
        aquí puedes lanzar otro Worker o simplemente parsear y mostrar en la UI.
        """
        is_valid_zpl = self.is_valid_zpl(zpl_text)

        if not zpl_text or not is_valid_zpl:
            self.copies_entry.setValue("")
            if zpl_text and not is_valid_zpl:
                self.set_status_message(
                    "ZPL ingresado no es valido",
                    duration=5,
                    countdown=True,
                    color="#BD2A2E",
                )
            self.labelViewer.clear_preview()
            self.updating_copies = False
            return

        inventory_id = self.extract_barcode(zpl_text)
        # En este punto, el ZPL es válido. Extraemos ^PQ y el barcode
        pq_index = zpl_text.find("^PQ")
        if pq_index != -1:
            # Encuentra el número de copias en el ZPL
            start_index = pq_index + 3
            end_index = zpl_text.find(",", start_index)

            if end_index == -1:
                end_index = len(zpl_text)

            copies_str = zpl_text[start_index:end_index]
            if copies_str.isdigit():
                self.copies_entry.setValue(copies_str)

            # Ajusta el ZPL para previsualizar con 1 copia
            new_zpl_text = zpl_text[:start_index] + "1,0,1,Y^XZ"

            if self.last_inventory_id and inventory_id == self.last_inventory_id:
                self.labelViewer.preview_label(zpl_text)
                # Liberamos el flag
                self.updating_copies = False
                return

            index = self.label_size_selector.currentIndex()
            label_size = self.label_size_selector.itemData(index, Qt.UserRole)
            query_params = {
                "label_size": label_size,
                "qty": copies_str if copies_str.isdigit() else "0",
            }

            # Falta ubicar cuando viene previsamente de un execute_search, y cuando entra unicamente a validate_and_update (Por modificar directamente el ZPL)
            self.reset_all(True, False)

            # F-FULL-OPS — el ZPL pegado también consulta el registro Full.
            self.refresh_registry_lookup(inventory_id)

            # Muestra overlay + spinner antes de iniciar el worker
            self.show_loading_overlay()

            # Crea el worker
            worker = ZplWorker(self.api, inventory_id, query_params, new_zpl_text)

            # Conecta la señal finished a la función que procesa el resultado
            worker.signals.finished.connect(self.handle_zpl_worker_result)

            # Ejecuta en el pool de hilos
            self.threadpool.start(worker)

        self.last_inventory_id = inventory_id

    def handle_zpl_worker_result(self, item, new_zpl_text):
        """Se llama cuando el ZplWorker termina."""
        self.hide_loading_overlay()

        if not item:
            # Manejar error al obtener el item
            self.set_status_message(
                "Fallo el obtener el item",
                duration=5,
                countdown=True,
                color="#BD2A2E",
            )
            self.labelViewer.clear_preview()
            return

        # Reutilizar la lógica para mostrar imágenes, etc.
        self.use_item_data(item)

        # Actualiza la vista previa con el ZPL modificado
        print("ACTUALIZA PREVIEW LABEL: handle_zpl_worker_result")
        self.labelViewer.preview_label(new_zpl_text)

        # Liberamos el flag
        self.updating_copies = False

    def extract_barcode(self, zpl_text):
        """
        Extracts the barcode from a ZPL code.

        :param zpl_text: ZPL content as a string.
        :return: Extracted barcode or None if not found.
        """
        # Patrón para encontrar el bloque ^BCN seguido de ^FD...^FS
        pattern = r"\^BCN.*?\^FD(.*?)\^FS"

        # Buscar el patrón en el texto ZPL
        match = re.search(pattern, zpl_text, re.DOTALL)

        if match:
            return match.group(1).strip()
        else:
            return None

    def update_zpl_from_copies(self):
        if self.updating_copies:  # Evita la recursión si validate_and_update_copies_from_zpl ya está en proceso
            return

        self.updating_zpl = True
        copies_text = self.copies_entry.text()

        if copies_text == "":
            zpl_text = self.zpl_textedit.toPlainText().strip()
            pq_index = zpl_text.find("^PQ")
            if pq_index != -1 and self.is_valid_zpl(zpl_text):
                # Reemplazar el número de copias existente
                start_index = pq_index + 3
                end_index = zpl_text.find(",", start_index)
                if end_index == -1:
                    end_index = len(zpl_text)
                new_zpl_text = zpl_text[:start_index] + zpl_text[end_index:]
                self.zpl_textedit.setPlainText(new_zpl_text)

        if copies_text.isdigit():
            new_copies = int(copies_text)
            zpl_text = self.zpl_textedit.toPlainText().strip()
            is_valid_zpl = self.is_valid_zpl(zpl_text)
            pq_index = zpl_text.find("^PQ")
            if pq_index != -1 and is_valid_zpl:
                # Reemplazar el número de copias existente
                start_index = pq_index + 3
                end_index = zpl_text.find(",", start_index)
                if end_index == -1:
                    end_index = len(zpl_text)
                new_zpl_text = zpl_text[:start_index] + str(new_copies) + zpl_text[end_index:]
                self.zpl_textedit.setPlainText(new_zpl_text)
            elif is_valid_zpl:
                # Añadir la instrucción ^PQ con el número de copias al final si no existe
                self.zpl_textedit.setPlainText(zpl_text + f"\n^PQ{new_copies},0,1,Y^XZ")

        self.updating_zpl = False

    def on_printer_selected(self, name):
        if name != "Seleccione una impresora":
            self.selected_printer_name = name
            self.settings.setValue("printer_name", self.printer_selector.currentText())
            self.clear_focus()
            # La impresora elegida cambia el resultado del panel de salud.
            QTimer.singleShot(300, self.run_health_check)

    def on_label_size_changed(self, index):
        zpl_text = self.zpl_textedit.toPlainText().strip().strip('"')
        inventory_id = self.extract_barcode(zpl_text)
        if inventory_id:
            copies_str = self.copies_entry.text()
            self.execute_search(inventory_id, copies_str)

    def clear_focus(self):
        """
        Método para quitar el foco de cualquier widget.
        """
        focused_widget = self.focusWidget()
        if focused_widget:
            focused_widget.clearFocus()

        # Si la tabla está en foco, o si quieres siempre limpiarla:
        if self.relationships_window and self.relationships_window.is_visible:
            if self.relationships_window.table.hasFocus():
                print("FUCUS EN TABLEEEEE=====")
                self.relationships_window.table.clearFocus()
                self.relationships_window.table.clearSelection()
        # También limpia la tabla de relationships_window
        # if self.relationships_window and self.relationships_window.is_visible:
        #     self.relationships_window.clear_focus_in_table()

    def mousePressEvent(self, event):
        """
        Quita el foco de cualquier widget cuando se hace clic fuera de ellos en la ventana.
        """
        self.clear_focus()
        super().mousePressEvent(event)

    def handle_global_key_press(self, event):
        """
        Maneja eventos de teclado para quitar el foco y otros controles.
        Solo se activarán los atajos si el foco no está en un QTextEdit o en un QLineEdit (con excepción de Up/Down).
        """
        # Con un diálogo modal activo (cartón del registro, QMessageBox, etc.)
        # los atajos globales NO deben tocar la ventana principal: Space
        # pausaría la impresión y Up/Down moverían las copias mientras el
        # usuario captura en el diálogo.
        if QApplication.activeModalWidget() is not None:
            return False

        # Ventanas de consulta (diagnóstico, pendientes, búsqueda): ahí Space,
        # flechas y Delete son navegación normal — jamás pausan ni detienen la
        # impresión. Se marcan con `exempt_global_shortcuts = True`.
        active_window = QApplication.activeWindow()
        if active_window is not None and active_window is not self and getattr(active_window, "exempt_global_shortcuts", False):
            return False

        focused_widget = QApplication.focusWidget()  # Obtener el widget actualmente enfocado

        key = event.key()

        # Si el foco está en un QTextEdit, permitir solo teclas de flecha de teclado
        if isinstance(focused_widget, QTextEdit):
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Delete, Qt.Key_Space):
                return False  # No procesar el atajo, permitir edición normal

        # Si el foco está en un QLineEdit, permitir solo teclas Up y Down
        if isinstance(focused_widget, QLineEdit):
            if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Delete, Qt.Key_Space):
                return False  # Permitir el uso normal

        # Si el foco está en un QTableWidget, permitir solo teclas de flecha de teclado
        if isinstance(focused_widget, QTableWidget):
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
                return False  # Permitir el uso normal

        # Procesamiento normal de atajos
        if key == Qt.Key_Left:
            # Disminuir el valor del slider
            current_value = self.delay_slider.value()
            if current_value > self.delay_slider.minimum():
                self.delay_slider.setValue(current_value - 1)
                self.delay_update_timer.start()  # Reinicia el temporizador
            return True  # Indica que 'consumimos' el evento
        elif key == Qt.Key_Right:
            # Aumentar el valor del slider
            current_value = self.delay_slider.value()
            if current_value < self.delay_slider.maximum():
                self.delay_slider.setValue(current_value + 1)
                self.delay_update_timer.start()  # Reinicia el temporizador
            return True
        elif key == Qt.Key_Space:
            # Pausar/reanudar la impresión
            # self.control_printing()
            # self.space_press_count += 1
            # if self.space_press_count == 1:
            self.space_press_timer.start()
            # elif self.space_press_count == 2:
            #     self.space_press_timer.stop()
            #     self.handle_double_space_press()
            self.clear_focus()
            return True
        elif key == Qt.Key_Delete:
            # Detener la impresión
            self.clear_focus()
            self.stop_printing()
            return True
        elif key == Qt.Key_Escape:
            self.clear_focus()
            return True
        elif key in (Qt.Key_Up, Qt.Key_Down):
            if event.key() == Qt.Key_Up:
                self.increment()
            elif event.key() == Qt.Key_Down:
                self.decrement()
            return True

        # Si la tecla no está en tu lista, no la consumes:
        return False

    def handle_single_space_press(self):
        """Handle single space key press for pausing/resuming."""
        self.space_press_count = 0
        self.control_printing()

    def handle_double_space_press(self):
        """Handle double space key press for immediate print and pause."""
        print("handle_double_space_press called")
        self.space_press_count = 0
        if self.print_thread is None or not self.print_thread.isRunning():
            self.start_printing(True)  # Start printing with flag
            self.print_thread.print_and_pause()
            self.is_paused = True
            self.print_thread.pause = True
        else:
            print("print_and_pause called")
            self.print_thread.print_and_pause()
            self.is_paused = True
            self.print_thread.pause = True
            # self.control_button.setText("Reanudar")
            # self.set_status_message("Impresión pausada")

    # def pause_printing(self):
    #     if self.print_thread:
    #         # self.is_paused = True
    #         self.control_button.setText("Reanudar")
    #         self.set_status_message("Impresión pausada")
    #     return

    def is_valid_zpl(self, zpl_text):
        """
        Verifica si el texto proporcionado es un ZPL válido.
        Esta función es básica y podría necesitar una lógica más compleja para validar ZPL de manera exhaustiva.
        """
        if re.search(r"^\^XA.*\^XZ$", zpl_text, re.DOTALL):
            return True
        return False

    def control_printing(self):
        # print("self.print_thread.isRunning():")
        # print("TRUE" if self.print_thread is not None and self.print_thread.isRunning() else "FALSE");
        if self.print_thread is None or not self.print_thread.isRunning():
            self.start_printing()
        elif self.print_thread and self.print_thread.isRunning():
            if self.is_paused:
                self.resume_printing()
            else:
                self.pause_printing()

    def pause_printing(self):
        if self.print_thread:
            self.is_paused = True
            self.control_button.setText("Reanudar")
            self.set_status_message("Impresión pausada")
            self.print_thread.toggle_pause()

    def resume_printing(self):
        print("Resuming printing")
        if self.print_thread and self.is_paused:
            self.is_paused = False
            self.control_button.setText("Pausar")
            self.set_status_message("")
            self.print_thread.toggle_pause()

    def stop_printing(self):
        if self.print_thread and self.print_thread.isRunning():
            self.print_thread.stop_printing()
            self.print_thread = None
            self.set_status_message("Impresión detenida... ", duration=10, countdown=True)
            # Reestablecer el UI para permitir una nueva impresión
            self.count_label.setText("0")
            self.stop_button.setEnabled(False)
            self.control_button.setText("Iniciar Impresión")
            QMessageBox.information(self, "Impresión detenida", "La impresión ha sido detenida.")

    def start_printing(self, initiated_by_double_click=False):
        copies_text = self.copies_entry.text()
        zpl_text = self.zpl_textedit.toPlainText()
        delay = self.delay_slider.value()

        # Asegurarse de que los campos no estén vacíos
        if not copies_text or not zpl_text:
            QMessageBox.warning(self, "Error de validación", "Los campos no pueden estar vacíos.")
            return

        copies = int(copies_text)

        # Asegurarse de que la cantidad de copias sea al menos una
        if copies <= 0:
            QMessageBox.warning(self, "Error de validación", "La cantidad de copias no puede ser cero.")
            return

        # Verificar que se haya seleccionado una impresora
        if not self.selected_printer_name or self.selected_printer_name == "Seleccione una impresora":
            QMessageBox.warning(
                self,
                "Impresora no seleccionada",
                "Por favor, selecciona una impresora antes de imprimir.",
            )
            return

        # Validar que el texto ZPL sea válido
        if not self.is_valid_zpl(zpl_text):
            QMessageBox.warning(self, "Error de validación", "Por favor, ingresa un código ZPL válido.")
            return

        # Utilizar hasAcceptableInput para verificar si el contenido de los campos es válido
        # if not self.copies_entry.hasAcceptableInput() or not self.delay_entry.hasAcceptableInput():
        if not self.copies_entry.hasAcceptableInput():
            QMessageBox.warning(self, "Error de validación", "Por favor, ingresa valores válidos.")
            return

        if self.print_thread is not None and self.print_thread.isRunning():
            QMessageBox.warning(self, "Advertencia", "Ya hay un proceso de impresión en curso.")
            return

        # Crea el hilo de impresión si no existe
        if self.print_thread is None:
            self.print_thread = PrintThread(copies, delay, zpl_text, self.selected_printer_name)
            self.print_thread.update_signal.connect(self.update_status)
            self.print_thread.finished_signal.connect(self.printing_finished)
            self.print_thread.error_signal.connect(self.show_error_message)
            self.print_thread.request_pause_signal.connect(self.pause_printing)
        else:
            # Si el hilo ya existe y está ejecutándose, actualiza las propiedades y continúa
            self.print_thread.set_copies_and_zpl(copies, zpl_text)

        print("initiated_by_double_click: ", initiated_by_double_click)
        self.print_thread.initiated_by_double_click = initiated_by_double_click  # Set the flag directly here

        self.set_status_message("")
        self.control_button.setText("Pausar")
        self.is_paused = False
        self.stop_button.setEnabled(True)

        # Inicia el hilo de impresión si no está en ejecución
        if not self.print_thread.isRunning():
            self.print_thread.start()

        # F-TAGGER-POT — reimpresión rápida: recuerda lo último lanzado.
        self._last_print = {"zpl": zpl_text, "copies": copies}

        # F-TAGGER-POT — arranca el conteo del trabajo: el hilo de impresión
        # reporta restantes y la diferencia alimenta los indicadores.
        self._job_prev_remaining = copies
        code_for_metrics = str(self.extract_barcode(zpl_text) or "").strip().upper()
        if self.current_lookup is not None and self.current_lookup.ok and self.current_lookup.inventory_id == code_for_metrics:
            self._job_registry = (self.current_lookup.registry_id, self.current_lookup.registry_name)
        else:
            self._job_registry = (None, None)

        # F-FULL-OPS — historial + registro Full. Diferido con singleShot para
        # que la impresión arranque YA: el diálogo de cartón jamás la retrasa.
        self._register_print_job(copies, zpl_text)

    def update_status(self, message):
        if self.print_thread and self.print_thread.isRunning():
            self.count_label.setText(message)
        self._record_printed_progress(message)

    def _record_printed_progress(self, remaining_text):
        """F-TAGGER-POT — cada tick del hilo de impresión trae las etiquetas
        RESTANTES: la diferencia contra el tick anterior son etiquetas que ya
        salieron y alimentan los contadores (sesión/hoy/ritmo/registro)."""
        try:
            remaining = int(str(remaining_text).strip())
        except (TypeError, ValueError):
            return
        if self._job_prev_remaining is None:
            self._job_prev_remaining = remaining
            return
        delta = self._job_prev_remaining - remaining
        self._job_prev_remaining = remaining
        if delta > 0:
            registry_id, registry_name = self._job_registry
            self.activity.record(delta, registry_id, registry_name)
            self.refresh_dashboard_metrics()

    def printing_finished(self):
        # Una vez finalizado el proceso de impresión, vuelve a habilitar el botón
        # de iniciar impresión y deshabilita el botón de pausa.
        print("Impresión completada...")
        self.control_button.setText("Iniciar Impresión")  # Restablece el texto del botón de pausa
        self.stop_button.setEnabled(False)
        self.is_paused = False  # Restablece el estado de pausa
        # Traceback (most recent call last):
        # File "C:\Users\Jonathan\Documents\DesarrolloSoftware\TecneuTagger\src\ui\main_window.py", line 800, in printing_finished
        # self.print_thread.stopped = False
        # AttributeError: 'NoneType' object has no attribute 'stopped'
        if self.print_thread:
            self.print_thread.stopped = False
        self.set_status_message("Impresión completada... ", duration=10, countdown=True)
        self.copies_entry.setValue("0")

    # ==================================================================
    # F-TAGGER-POT — Diagnóstico (self-test + chequeo periódico)
    # ==================================================================

    def run_health_check(self):
        """Lanza el chequeo de salud en el pool (nunca en el hilo de UI)."""
        if self._health_in_flight:
            return
        self._health_in_flight = True
        import socket

        device_auth = self.api.interceptor.device_auth
        api_key = self.api.interceptor.api_key or device_auth.settings.value("device_api_key", None)
        device_line = f"{socket.gethostname()} · {'dispositivo enrolado' if api_key else 'dispositivo SIN enrolar'}"
        worker = HealthCheckWorker(
            self.api.interceptor.base_url,
            str(api_key) if api_key else None,
            self.selected_printer_name,
            self.labeled_dispatcher.pending_count(),
            APP_VERSION,
            device_line,
        )
        worker.signals.finished.connect(self.handle_health_report)
        self.threadpool.start(worker)

    def handle_health_report(self, report):
        self._health_in_flight = False
        self.dashboard_strip.set_report(report)
        self.health_window.set_report(report)
        if self._selftest_pending:
            self._selftest_pending = False
            problems = report.problems
            if problems:
                self.set_status_message(
                    f"Self-test: {len(problems)} punto{'s' if len(problems) != 1 else ''} por revisar — abre el diagnóstico (Ctrl+D).",
                    duration=10,
                    color="#B26A00",
                )

    # ==================================================================
    # F-TAGGER-POT — Utilidades (reimpresión, pendientes, búsqueda global)
    # ==================================================================

    def reprint_last(self):
        """Ctrl+R: vuelve a imprimir lo último lanzado, sin re-escanear."""
        if not self._last_print or not self._last_print.get("zpl"):
            self.set_status_message("Aún no hay nada impreso en esta sesión.", duration=5, color="#B26A00")
            return
        if self.print_thread is not None and self.print_thread.isRunning():
            self.set_status_message("Espera a que termine la impresión en curso.", duration=5, color="#B26A00")
            return
        self.updating_zpl_by_api = True
        self.zpl_textedit.setPlainText(self._last_print["zpl"])
        self.copies_entry.setValue(str(self._last_print["copies"]))
        self.set_status_message("Reimprimiendo la última etiqueta…", duration=3, color="#28A745")
        self.start_printing()

    def load_zpl_for_reprint(self, zpl, copies):
        """Doble clic en el historial: recarga esa etiqueta LISTA para imprimir
        (sin arrancar sola — el operador revisa y presiona Iniciar Impresión)."""
        if self.print_thread is not None and self.print_thread.isRunning():
            self.set_status_message("Espera a que termine la impresión en curso.", duration=5, color="#B26A00")
            return
        self.updating_zpl_by_api = True
        self.zpl_textedit.setPlainText(zpl)
        if copies:
            self.copies_entry.setValue(str(copies))
        code = self.extract_barcode(zpl)
        if code:
            self.refresh_registry_lookup(code)
        self.raise_()
        self.activateWindow()
        self.set_status_message("Etiqueta recargada del historial — revisa y presiona Iniciar Impresión.", duration=6, color="#28A745")

    def open_code_from_tool(self, code):
        """Desde pendientes o búsqueda global: buscar el código en la principal."""
        self.search_bar.setText(str(code))
        self.raise_()
        self.activateWindow()
        self.execute_search()

    def refresh_pending_rows(self):
        self.pending_window.show_loading()
        worker = ApiCallWorker(self.api.get_full_registry_pending)
        worker.signals.finished.connect(self.handle_pending_result)
        self.threadpool.start(worker)

    def handle_pending_result(self, result):
        status, body = result if isinstance(result, tuple) else (None, None)
        outcome, registry_name, rows = parse_pending_response(status, body)
        self.pending_window.set_result(outcome, registry_name, rows)

    def run_global_search(self, query):
        worker = ApiCallWorker(self.api.search_items, query)
        worker.signals.finished.connect(self.handle_global_search_result)
        self.threadpool.start(worker)

    def handle_global_search_result(self, result):
        status, body = result if isinstance(result, tuple) else (None, None)
        outcome, items = parse_search_response(status, body)
        self.search_window.set_result(outcome, items)

    # ==================================================================
    # F-TAGGER-POT — Indicadores (productividad + progreso del registro)
    # ==================================================================

    def refresh_dashboard_metrics(self):
        """Repinta la línea de indicadores de la franja inferior."""
        self.dashboard_strip.set_metrics_text(format_metrics_line(self.activity))
        session_in_registry = self.activity.registry_count(self.registry_progress.registry_id) if self.registry_progress else 0
        text, tooltip = format_registry_line(self.registry_progress, session_in_registry)
        self.dashboard_strip.set_registry_text(text, tooltip)

    def _apply_registry_progress(self, progress):
        self.registry_progress = progress
        self.refresh_dashboard_metrics()

    def poll_registry_summary(self):
        """Sondea el resumen del registro (contrato propuesto, degradable)."""
        if self._summary_available is False or self._summary_in_flight:
            return
        self._summary_in_flight = True
        worker = ApiCallWorker(self.api.get_full_registry_summary)
        worker.signals.finished.connect(self.handle_summary_result)
        self.threadpool.start(worker)

    def handle_summary_result(self, result):
        self._summary_in_flight = False
        status, body = result if isinstance(result, tuple) else (None, None)
        outcome, progress = parse_summary_response(status, body)
        if outcome == "ok":
            self._summary_available = True
            self._apply_registry_progress(progress)
        elif outcome == "no_registry":
            self._summary_available = True
            self._apply_registry_progress(None)
        elif outcome == "unavailable":
            # El API aún no publica el endpoint: dejar de sondear sin ruido.
            # El progreso seguirá llegando por el totals_cache del labeled.
            self._summary_available = False
            self.summary_timer.stop()
        # "offline": se reintenta en el siguiente ciclo del timer.

    def poll_current_lookup(self):
        """Refresco silencioso del plan del código en pantalla (sin spinner):
        otro colaborador pudo surtir, encajar o confirmar la fila entretanto."""
        if not self.current_scan_code:
            return
        if self.current_lookup is None or not self.current_lookup.ok:
            return  # los errores ya tienen su botón «Reintentar» explícito
        if QApplication.activeModalWidget() is not None:
            return  # jamás repintar el plan debajo del diálogo de cartón
        worker = FullRegistryLookupWorker(self.api, self.current_scan_code)
        worker.signals.finished.connect(self.handle_registry_lookup)
        self.threadpool.start(worker)

    # ==================================================================
    # F-FULL-OPS — Integración con el Registro de envíos Full
    # ==================================================================

    def focus_search_bar(self):
        """Ctrl+F: deja la barra lista para escanear/pegar el siguiente código."""
        self.search_bar.setFocus()
        self.search_bar.selectAll()

    def refresh_registry_lookup(self, inventory_id, force=False):
        """Consulta el registro Full abierto para un código (en segundo plano).

        Solo aplica a códigos con formato de inventory_id (AAAA00000); si el
        mismo código ya tiene lookup exitoso vigente no se repite (salvo force).
        """
        code = str(inventory_id or "").strip().upper()
        if not INVENTORY_ID_RE.match(code):
            self.current_scan_code = None
            self.current_lookup = None
            self.registry_panel.clear()
            return
        if not force and self.current_lookup is not None and self.current_lookup.ok and self.current_lookup.inventory_id == code:
            return
        self.current_scan_code = code
        self.current_lookup = None
        self.registry_panel.show_loading(code)
        worker = FullRegistryLookupWorker(self.api, code)
        worker.signals.finished.connect(self.handle_registry_lookup)
        self.threadpool.start(worker)

    def handle_registry_lookup(self, lookup):
        """Aterriza el resultado del lookup (ignora respuestas de códigos viejos)."""
        if lookup.inventory_id != self.current_scan_code:
            return
        self.current_lookup = lookup
        self.registry_panel.set_lookup(lookup)

    def _register_print_job(self, copies, zpl_text):
        """Anota la impresión en el historial y, si el código está (o puede
        estar) en el registro Full, ofrece registrar el etiquetado. La
        impresión ya corre: aquí nada la puede frenar."""
        code = str(self.extract_barcode(zpl_text) or "").strip().upper()
        title = self.item_info_panel.title_label.text() or None
        history_id = self.history_window.add_entry(code or None, title, copies, zpl=zpl_text)
        if not INVENTORY_ID_RE.match(code):
            self.history_window.set_registry_status(history_id, "No aplica (código sin formato Full)", "#888888")
            return
        # Diferido: el diálogo se abre con la impresión ya andando.
        QTimer.singleShot(0, lambda: self._offer_registry_labeled(history_id, code, copies))

    def _offer_registry_labeled(self, history_id, inventory_id, copies):
        lookup = self.current_lookup if (self.current_lookup and self.current_lookup.inventory_id == inventory_id) else None
        row = None
        if lookup and lookup.ok:
            visible_rows = [r for r in lookup.rows if r.state != "removed"]
            if not visible_rows:
                self.history_window.set_registry_status(history_id, "Fuera del registro abierto", "#888888")
                return
            row = self.registry_panel.selected_row()
            if row is None or row.inventory_id != inventory_id:
                row = visible_rows[0]
        elif lookup and not lookup.ok and not lookup.is_transport_error:
            # Error definitivo del API (p. ej. no hay registro abierto): nada que registrar.
            self.history_window.set_registry_status(history_id, lookup.error_msg or "Sin registro abierto", "#888888")
            return
        # lookup None o fallo de red → modo sin conexión (fila desconocida): el
        # diálogo pide cartón/unidades y el envío queda en cola hasta reconectar.

        dialog = CartonDialog(
            self,
            lookup if (lookup and lookup.ok) else None,
            row,
            inventory_id,
            copies,
            operator_name=self._last_operator(),
            recent_operators=self._recent_operators(),
        )
        if dialog.exec_() != QDialog.Accepted:
            self.history_window.set_registry_status(history_id, "Omitido (solo impresión)", "#888888")
            return

        operator = dialog.operator_name()
        self._save_operator(operator)
        cartons = dialog.cartons()  # None = mantener los cartones ya registrados
        entry = self.labeled_dispatcher.enqueue(inventory_id, row.id if row else None, cartons, copies, operator or None)
        self._history_by_dispatch[entry["id"]] = history_id
        if cartons:
            self.history_window.set_cartons(history_id, ", ".join(f"{c} ({q} u.)" for c, q in cartons))
        elif row and row.boxes:
            self.history_window.set_cartons(history_id, ", ".join(f"{c} ({q} u.)" for c, q in row.boxes))
        self.history_window.set_registry_status(history_id, "Enviando al registro…", "#B26A00")

    def handle_labeled_queue_changed(self, count):
        if count > 0:
            self.queue_label.setText(
                f"⏳ {count} etiquetado{'s' if count != 1 else ''} en cola — se reenvía{'n' if count != 1 else ''} solo{'s' if count != 1 else ''} al volver la conexión"
            )
            self.queue_frame.show()
            for history_id in self._history_by_dispatch.values():
                self.history_window.set_registry_status(history_id, "En cola (reintento automático)", "#B26A00")
        else:
            self.queue_frame.hide()

    def handle_labeled_delivered(self, entry, body):
        history_id = self._history_by_dispatch.pop(entry.get("id"), None)
        if history_id:
            self.history_window.set_registry_status(history_id, "✓ Registrado en el registro", "#28A745")
        # F-TAGGER-POT — el labeled trae el totals_cache fresco del registro:
        # progreso X/Y sin costo extra (aunque el endpoint de resumen no exista).
        totals = body.get("totals_cache") if isinstance(body, dict) else None
        if totals:
            registry_name = self.registry_progress.registry_name if self.registry_progress else None
            if self.current_lookup is not None and self.current_lookup.ok:
                registry_name = self.current_lookup.registry_name or registry_name
            progress = parse_totals_cache({"_id": body.get("_id"), "name": registry_name}, totals)
            if progress is not None:
                self._apply_registry_progress(progress)
        warnings = body.get("warnings") or []
        message = "Etiquetado registrado en el registro Full."
        if warnings:
            message += f" {warnings[0]}"
        self.set_status_message(message, duration=5, color="#28A745")
        # La fila cambió de estado: refresca el plan si el código sigue en pantalla.
        if self.current_scan_code and self.current_scan_code == entry.get("inventory_id"):
            self.refresh_registry_lookup(self.current_scan_code, force=True)

    def handle_labeled_retry_scheduled(self, entry, message):
        """Rechazo transitorio (registro en cierre): la entrada sigue en cola —
        el historial NO se desmarca y el aviso va en ámbar, no en rojo."""
        history_id = self._history_by_dispatch.get(entry.get("id"))
        if history_id:
            self.history_window.set_registry_status(history_id, f"⏳ {message}", "#B26A00")
        self.set_status_message(f"Registro Full: {message}", duration=8, color="#B26A00")

    def handle_labeled_failed(self, entry, message, permanent):
        history_id = self._history_by_dispatch.pop(entry.get("id"), None)
        if history_id:
            self.history_window.set_registry_status(history_id, f"✗ {message}", "#BD2A2E")
        self.set_status_message(f"Registro Full: {message}", duration=8, color="#BD2A2E")

    # ------------------ Operador (persistente entre sesiones) ------------------

    def _last_operator(self):
        return str(self.settings.value("full_registry/operator_name", "") or "")

    def _recent_operators(self):
        raw = self.settings.value("full_registry/recent_operators", "")
        try:
            names = json.loads(str(raw)) if raw else []
            return [str(n) for n in names if n]
        except (ValueError, TypeError):
            return []

    def _save_operator(self, name):
        name = (name or "").strip()
        if not name:
            return
        self.settings.setValue("full_registry/operator_name", name)
        recent = [name] + [n for n in self._recent_operators() if n.lower() != name.lower()]
        self.settings.setValue("full_registry/recent_operators", json.dumps(recent[:10]))

    def toggle_emergent_windows(self):
        """
        Si el carrusel o la tabla están visibles, los oculta;
        de lo contrario, vuelve a mostrarlos,
        pero sin perder la información que ya tenían.
        """
        if self.carousel.is_visible or self.relationships_window.is_visible:
            self.carousel.hide_carousel()  # Esto no borra las imágenes
            self.relationships_window.hide_relationships()
        else:
            # Solo lo mostramos si ya tenía imágenes cargadas (o si lo deseas, siempre).
            if self.carousel.images:
                self.carousel.show_carousel(parent_geometry=self.geometry())
            # Solo lo mostramos si ya tenía data cargada
            row_count = self.relationships_window.table.rowCount()
            if row_count > 0:
                self.relationships_window.show_relationships(parent_geometry=self.geometry())

        self.clear_focus()

    def toggle_always_on_top(self, checked, play_sound=True):
        """
        Aplica el modo 'Always on Top' en Windows con llamadas nativas.
        En otras plataformas podrías usar setWindowFlags como fallback.
        """
        # Reproducir sonido SOLO si play_sound es True
        if play_sound:
            if checked:
                self.open_sound_player.play()  # Sonido cuando se activa
            else:
                self.close_sound_player.play()  # Sonido cuando se desactiva

        if sys.platform == "win32":
            # Obtenemos el HWND
            hwnd = self.winId().__int__()  # Convertir PyQt handle a int

            if checked:
                # Colocar en topmost
                SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                self.toggle_label.setText("Ventana fijada")
            else:
                # Quitar topmost
                SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                self.toggle_label.setText("Fijar ventana")
        else:
            # Fallback para macOS / Linux
            # O simplemente conserva tu lógica anterior con setWindowFlags
            flags = self.windowFlags()
            if checked:
                # Activar "Always on Top"
                flags |= Qt.WindowStaysOnTopHint
                self.toggle_label.setText("Ventana fijada")
            else:
                # Desactivar "Always on Top"
                flags &= ~Qt.WindowStaysOnTopHint
                self.toggle_label.setText("Fijar ventana")
            self.setWindowFlags(flags)
            self.show()

    def closeEvent(self, event):
        # Guardar el nombre de la impresora seleccionada
        self.settings.setValue("printer_name", self.printer_selector.currentText())

        # Guardar el último valor del delay slider
        self.settings.setValue("delay_value", self.delay_slider.value())

        super().closeEvent(event)

    def update_relationships_position(self):
        """Update the carousel position to align with the main window."""
        if self.relationships_window.is_visible:
            self.relationships_window._configure_geometry(parent_geometry=self.geometry())

    def update_carousel_position(self):
        """Update the carousel position to align with the main window."""
        if self.carousel.is_visible:
            self.carousel._configure_geometry(parent_geometry=self.geometry())

    def moveEvent(self, event):
        """Update the carousel's position when the main window moves."""
        self.update_carousel_position()
        self.update_relationships_position()
        if self.loading_overlay is not None:
            self.loading_overlay.setGeometry(self.rect())
        super().moveEvent(event)

    def resizeEvent(self, event):
        """Update the carousel's position when the main window resizes."""
        self.update_carousel_position()
        self.update_relationships_position()
        if self.loading_overlay is not None:
            self.loading_overlay.setGeometry(self.rect())
        super().resizeEvent(event)  # Mantiene el comportamiento original
