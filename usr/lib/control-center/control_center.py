

#!/usr/bin/env python3
"""Control Center — GUI GTK 4 (PyGObject).

Interfaz gráfica nativa de GNOME y XFCE (GTK 4 vía GObject
introspection) para la reescritura en Python de Stacer
(https://github.com/QuentiumYT/Stacer). Aplicación local, tema claro
y sobrio, con panel de gráficos de CPU y RAM en vivo y las seis
funciones: limpiador, servicios, repositorios, procesos, inicio
(autostart) y desinstalador.

Dependencias (todas en los repositorios de Debian 13 y Ubuntu 24.04):
  sudo apt install python3-gi gir1.2-gtk-4.0 python3-psutil

Uso:
  python3 control_center.py
  (o el comando instalado por el paquete .deb: control-center)

Las operaciones que requieren privilegios se elevan siempre con
pkexec, igual que CommandUtil::sudoExec del Stacer original, y se
ejecutan en un hilo para no congelar la interfaz (el diálogo de
contraseña de polkit necesita el bucle principal activo).
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import warnings

# Gtk.TreeView / Gtk.ListStore están deprecados desde GTK 4.14 en favor
# de Gtk.ColumnView / GListStore, pero siguen funcionando perfectamente.
# Silenciamos sus avisos para no ensuciar la consola del usuario.
warnings.filterwarnings("ignore", category=DeprecationWarning)
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import desinstalador   # desinstalador de paquetes
import discos         # dispositivos de bloque y puntos de montaje
import inicio          # programas de inicio
import limpiador       # lógica del limpiador de sistema
import procesos        # gestor de procesos
import redes           # gestión de /etc/hosts y DNS
import repositorios    # gestor de repositorios APT
import servicios       # gestión de servicios systemd

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    gi.require_version("Pango", "1.0")
    from gi.repository import Gdk, GLib, Gtk, Pango
except (ImportError, ValueError) as exc:
    sys.exit(
        "La GUI GTK necesita PyGObject y GTK 4 (import fallido).\n"
        f"  Motivo real: {exc}\n"
        "  Instalación (Debian 13 y Ubuntu 24.04):\n"
        "    sudo apt install python3-gi gir1.2-gtk-4.0 python3-psutil\n"
    )

try:
    import psutil  # opcional: solo para el panel de CPU/RAM
except ImportError:
    psutil = None


# ---------------------------------------------------------------- estilos

CSS = """
window { font-size: 13px; background-color: #f1f4f9; }
.sidebar   { background-color: #ffffff; border-right: 1px solid #e2e8f0; }
headerbar { background-color: #1e3a8a; background-image: none; }
headerbar label { color: #f8fafc; font-weight: 700; }
.titulo-ventana { color: #ffffff; font-weight: 800; font-size: 16px;
                  letter-spacing: 0.3px; }
/* Botones de ventana estilo mac («semáforo»): círculos de color
   (petición de Esteban); glifo oscuro solo al pasar el ratón.
   Especificidad de button.ctl y background-image: none en TODOS
   los estados porque los temas pintan degradados que tapan el
   color y ensanchan el botón. */
button.ctl, button.ctl:hover, button.ctl:active, button.ctl:checked,
button.ctl:focus, button.ctl:backdrop, button.ctl:hover:backdrop {
    border: none; box-shadow: none; outline: none;
    background-image: none; border-radius: 9999px;
    min-width: 16px; min-height: 16px; padding: 0; margin: 0;
    transition: none;
}
button.ctl label { color: rgba(0, 0, 0, 0.0); font-weight: 800;
                   font-size: 9px; }
button.ctl:hover label { color: rgba(20, 20, 20, 0.65); }
button.ctl:active { opacity: 0.75; }
button.ctl:backdrop { opacity: 0.6; background-color: currentColor; }
button.ctl-cerrar    { background-color: #ff5f57; }
button.ctl-cerrar:hover { background-color: #ff5f57; }
button.ctl-cerrar:active { background-color: #ff5f57; }
button.ctl-minimizar  { background-color: #febc2e; }
button.ctl-minimizar:hover { background-color: #febc2e; }
button.ctl-minimizar:active { background-color: #febc2e; }
button.ctl-maximizar  { background-color: #28c840; }
button.ctl-maximizar:hover { background-color: #28c840; }
button.ctl-maximizar:active { background-color: #28c840; }
/* GTK 4 marca la barra con :backdrop cuando la ventana PIERDE el foco:
   oscura con foco, clara y apagada sin él (antes era fija y se veía
   al revés en algunos temas). */
headerbar:backdrop { background-color: #f1f4f9; }
headerbar:backdrop label { color: #64748b; }
.titulo    { font-size: 19px; font-weight: 800; color: #1e293b; }
.subtitulo { color: #64748b; font-size: 13px; }
.resumen   { color: #1e3a8a; font-size: 13px; background-color: #e0e7ff;
             padding: 8px 12px; border-radius: 8px; }
.boton-ppal > label { font-weight: 700; }
/* Cabecera de opciones de cada modo del panel Paquetes (petición de
   Esteban): fondo de COLOR que separa visualmente la zona de opciones
   de arriba de los resultados que se despliegan debajo. */
.cabecera-modo { background-color: #eef2ff; border: 1px solid #c7d2fe;
                  border-radius: 10px; padding: 10px 14px; }
button { border-radius: 8px; }
frame { background-color: #ffffff; border-radius: 12px;
        border: 1px solid #e2e8f0; padding: 2px; }
progressbar trough   { background-color: #e2e8f0; border-radius: 6px; min-height: 10px; }
progressbar progress { background-color: #2563eb; border-radius: 6px; min-height: 10px; }
checkbutton label { padding: 3px 0; }
entry { min-height: 34px; }
.analisis { color: #92400e; background-color: #fef3c7;
            padding: 6px 10px; border-radius: 8px; font-size: 13px; }
.estado-ok       { color: #16a34a; font-weight: 700; }
.estado-off      { color: #dc2626; font-weight: 700; }
.estado-arranque { color: #2563eb; font-weight: 600; }
frame.editor { border: 2px solid #93c5fd; background-color: #f8fafc; }
.recos row { padding: 8px 10px; }
.recos > list > row:hover { background-color: #eff6ff; }
/* Pestañas visibles de verdad: con algunos temas de XFCE el
   StackSwitcher se ve como texto plano y no se distingue la
   pestaña activa (por eso confundían Instalar y Desinstalar). */
stackswitcher button { border: 1px solid #cbd5e1; border-radius: 8px;
                       margin: 0 3px; padding: 5px 16px;
                       background-color: #ffffff; font-weight: 600;
                       color: #475569; }
stackswitcher button:hover { background-color: #eff6ff; border-color: #93c5fd; }
stackswitcher button:checked { background-color: #1e3a8a; background-image: none;
                               color: #ffffff; font-weight: 800;
                               border-color: #1e3a8a;
                               border-bottom: 3px solid #fbbf24; }
stackswitcher button:checked:hover { background-color: #1e3a8a; color: #ffffff; }
stackswitcher button:backdrop { opacity: 1.0; }
stackswitcher button:checked:backdrop { background-color: #3b5bb5; color: #e2e8f0; }
"""

PANEL_INFOS = [
    ("📊 Panel del sistema", "dashboard"),
    ("🧹 Limpiador", "limpiador"),
    ("🖥️ Procesos", "procesos"),
    ("⚙️ Servicios", "servicios"),
    ("📦 Repositorios", "repositorios"),
    ("📦 Paquetes", "paquetes"),
    ("🚀 Inicio", "inicio"),
    ("💽 Discos", "discos"),
    ("🌐 Red", "red"),
    ("📖 Manual de usuario", "manual"),
    ("ℹ️ Acerca de", "acerca"),
]

MAX_MUESTRAS = 60


# ---------------------------------------------------------------- utilidades

def version_instalada() -> str:
    """Versión del paquete instalado, leída del changelog.gz: así la
    GUI, «Acerca de» y el --version no llevan constantes a mano
    que se quedan viejas con cada release."""
    try:
        import gzip
        with gzip.open("/usr/share/doc/control-center/changelog.gz",
                       "rt") as f:
            m = re.match(r"control-center \(([^)]+)\)", f.readline())
        if m:
            return m.group(1)
    except (OSError, UnicodeDecodeError):
        pass
    return "(desconocida: falta el changelog del paquete)"


def pkexec(cmd: list[str]) -> bool:
    """Ejecuta un comando con pkexec (equivalente a sudoExec de Stacer)."""
    try:
        subprocess.run(["pkexec", *cmd], check=True)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def en_hilo(fn, luego, ventana):
    """Lanza fn (bloqueante) en un hilo y llama luego(ok) en el hilo principal.

    Mientras tanto deja la ventana insensible; pkexec necesita el bucle
    principal de GTK vivo para mostrar el diálogo de contraseña.
    """
    ventana.set_sensitive(False)
    def hilo():
        try:
            ok = fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            print("Control Center: una operación en segundo plano falló "
                  "(traza arriba). Copia y piona si se repite.",
                  file=sys.stderr)
            ok = False
        def volver():
            ventana.set_sensitive(True)
            luego(ok)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(volver)
    threading.Thread(target=hilo, daemon=True).start()


def en_hilo_ligero(fn, luego, bloquear=None):
    """Como en_hilo, pero sin dejar insensible toda la ventana: solo se
    desactivan los widgets de 'bloquear' (p. ej. los botones del panel).
    Pensado para recargar listas sin el parpadeo de la ventana completa;
    el bucle principal sigue vivo para los diálogos de pkexec."""
    if bloquear:
        for w in bloquear:
            w.set_sensitive(False)
    def hilo():
        try:
            ok = fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            print("Control Center: una operación en segundo plano falló "
                  "(traza arriba). Copia y piona si se repite.",
                  file=sys.stderr)
            ok = False
        def volver():
            if bloquear:
                for w in bloquear:
                    w.set_sensitive(True)
            luego(ok)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(volver)
    threading.Thread(target=hilo, daemon=True).start()


def mensaje(ventana, texto, tipo=Gtk.MessageType.INFO):
    dlg = Gtk.MessageDialog(transient_for=ventana, modal=True,
                            destroy_with_parent=True, message_type=tipo,
                            buttons=Gtk.ButtonsType.OK, text=texto)
    dlg.connect("response", lambda d, *_: d.destroy())
    dlg.show()


def confirmar(ventana, texto, si):
    dlg = Gtk.MessageDialog(transient_for=ventana, modal=True,
                            destroy_with_parent=True,
                            message_type=Gtk.MessageType.QUESTION,
                            buttons=Gtk.ButtonsType.YES_NO, text=texto)
    def resp(d, r):
        d.destroy()
        if r == Gtk.ResponseType.YES:
            si()
    dlg.connect("response", resp)
    dlg.show()


def etiqueta(texto, css=None):
    l = Gtk.Label(label=texto, halign=Gtk.Align.START)
    if css:
        l.set_css_classes([css])
    l.set_wrap(True)
    return l


def fila_boton(texto, al_pulsar, ppal=False):
    """Botón estándar de la barra de acciones."""
    b = Gtk.Button(label=texto)
    if ppal:
        b.set_css_classes(["suggested-action", "boton-ppal"])
    b.connect("clicked", al_pulsar)
    return b


def mostrar_avisos_update(ventana, avisos):
    """Los avisos de apt durante 'apt-get update' (líneas W:/E:/N:;
    p. ej. claves débiles o repositorios sin una arquitectura) se
    muestran SIEMPRE al terminar (petición de Esteban): un aviso hoy
    es un 'apt update' feo mañana."""
    if not avisos:
        return
    texto = "\n".join(a.strip() for a in avisos[:20])
    if len(avisos) > 20:
        texto += "\n…"
    ventana.toast(f"⚠ {len(avisos)} aviso(s) de apt al actualizar "
                  "(mira el cuadro de avisos).")
    GLib.idle_add(
        lambda: mensaje(ventana,
                        "Avisos de apt durante la actualización:\n\n"
                        + texto, Gtk.MessageType.WARNING))


def saneo_arquitecturas(ventana, avisos, bloquear=None):
    """Corrección AUTOMÁTICA de los avisos «Omitiendo… no admite la
    arquitectura i386» (petición de Esteban): el repositorio .sources
    recibe 'Architectures: <nativa>' en UNA elevación agrupada. Los
    avisos que no son de este tipo (claves débiles, etc.) no se
    corrigen: solo se mostraron en el cuadro."""
    if not avisos:
        return

    def hazlo():
        return repositorios.sanear_arquitecturas(avisos)

    def luego(res):
        corregidas, motivos = res or ([], [])
        if corregidas:
            nombres = ", ".join(s.file_path.name for s, _a in corregidas)
            ventana.toast(f"✔ «Architectures:» añadido a {nombres}; a "
                          "la próxima actualización ya no avisará de "
                          "la arquitectura.")
        for m in motivos:
            print("Control Center: arquitectura sin corregir: " + m,
                  file=sys.stderr)

    en_hilo_ligero(hazlo, luego, bloquear=bloquear)


def _url_ok(uri, espera=6):
    """True si la URI del repositorio «existe»: responde alguien. Un 404
    o 403 también cuenta (el servidor está ahí); falla solo si nadie
    responde (DNS, conexión rechazada, timeout). Las URI file:, cdrom:,
    ftp:… no se comprueban (dan True por sistema)."""
    esquema = str(uri).split(":", 1)[0].strip().lower()
    if esquema not in ("http", "https"):
        return True
    try:
        urllib.request.urlopen(
            urllib.request.Request(uri, method="HEAD"), timeout=espera)
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:  # noqa: BLE001
        return False


def enfocar(entrada, ventana, intentos=8):
    """Lleva el foco de teclado a 'entrada' con reintentos verificados.

    En GTK 4, grab_focus() sobre un widget recién mostrado y aún sin
    mapear se ignora en silencio: el foco se queda en el botón pulsado,
    las teclas no llegan a ningún Entry y IBus las encola (de ahí el
    «Events queue growing too big»). Reintentamos desde el bucle
    principal hasta que la ventana confirma que el Entry lo tiene."""
    def paso(n=[0]):
        if ventana.get_focus() is entrada or n[0] >= intentos:
            return GLib.SOURCE_REMOVE
        n[0] += 1
        entrada.grab_focus()
        if n[0] == 1:
            ventana.present()      # por si la ventana perdió el foco X
        return GLib.SOURCE_CONTINUE
    entrada.grab_focus()           # intento inmediato (a veces basta)
    GLib.timeout_add(70, paso)


# ---------------------------------------------------------------- gráficas

class Grafica(Gtk.DrawingArea):
    """Gráfica de línea en vivo (últimos 60 puntos) dibujada con Cairo."""

    def __init__(self, titulo: str, unidad: str = "%", dinamica: bool = False,
                 formato=None, color=(0.114, 0.306, 0.847)):
        """dinamica=True escala el eje Y al máximo histórico en vez de 0-100.

        color: tupla RGB (0-1) para la línea, el relleno y el valor.
        """
        super().__init__()
        self.titulo = titulo
        self.color = color
        self.unidad = unidad
        self.dinamica = dinamica
        self.formato = formato or (lambda v: f"{v:.1f} {self.unidad}")
        self.muestras: deque = deque(maxlen=MAX_MUESTRAS)
        self.set_hexpand(True)
        self.set_vexpand(False)
        self.set_size_request(-1, 170)
        self.set_draw_func(self._dibujar)

    def push(self, valor: float) -> None:
        v = max(0.0, float(valor))
        if not self.dinamica:
            v = min(v, 100.0)
        self.muestras.append(v)
        self.queue_draw()

    def _dibujar(self, _area, cr, ancho, alto):
        m_sup, m_inf = 26.0, 10.0
        zona_h = alto - m_sup - m_inf

        # fondo blanco y rejilla suave
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        cr.set_source_rgb(0.933, 0.941, 0.953)   # #eef0f3
        cr.set_line_width(1)
        for i in range(1, 4):
            y = m_sup + zona_h * i / 4
            cr.move_to(6, y)
            cr.line_to(ancho - 6, y)
            cr.stroke()

        # título y valor actual
        cr.set_source_rgb(0.42, 0.45, 0.50)      # #6b7280
        cr.set_font_size(10)
        cr.move_to(8, 18)
        cr.show_text(self.titulo)
        if self.muestras:
            cr.set_source_rgb(*self.color)
            cr.select_font_face("sans", 0, 1)        # bold
            texto = self.formato(self.muestras[-1])
            _x, _y, ancho_t, _a, _d, _h = cr.text_extents(texto)
            cr.move_to(ancho - 8 - ancho_t, 18)
            cr.show_text(texto)
            cr.select_font_face("sans", 0, 0)
            cr.set_font_size(10)

        # línea + área
        if len(self.muestras) >= 2:
            limite = 100.0
            if self.dinamica:
                limite = max(max(self.muestras) * 1.05, 1.0)
            paso = (ancho - 12) / (MAX_MUESTRAS - 1)
            desplaz = MAX_MUESTRAS - len(self.muestras)
            puntos = [
                (6 + (desplaz + i) * paso, m_sup + zona_h * (1 - v / limite))
                for i, v in enumerate(self.muestras)
            ]
            cr.set_source_rgb(*self.color)
            cr.set_line_width(2)
            for i, (x, y) in enumerate(puntos):
                cr.line_to(x, y) if i else cr.move_to(x, y)
            cr.stroke()
            # relleno translúcido al 10 %
            cr.set_source_rgba(*self.color, 0.10)
            x0, _ = puntos[0]
            x1, y1 = puntos[-1]
            cr.move_to(x0, m_sup + zona_h)
            for x, y in puntos:
                cr.line_to(x, y)
            cr.line_to(x1, m_sup + zona_h)
            cr.close_path()
            cr.fill()


# ------------------------------------------------- información del sistema

def cpu_modelo() -> str:
    try:
        for linea in Path("/proc/cpuinfo").read_text().splitlines():
            if linea.startswith("model name"):
                return linea.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "desconocido"


def os_bonito() -> str:
    try:
        for linea in Path("/etc/os-release").read_text().splitlines():
            if linea.startswith("PRETTY_NAME="):
                return linea.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return f"{platform.system()} {platform.release()}"


def humaniza_duracion(seg: float) -> str:
    seg = int(seg)
    dias, resto = divmod(seg, 86400)
    horas, resto = divmod(resto, 3600)
    minutos, _ = divmod(resto, 60)
    partes = []
    if dias:
        partes.append(f"{dias} d")
    if horas:
        partes.append(f"{horas} h")
    partes.append(f"{minutos} min")
    return " ".join(partes)
# ---------------------------------------------------------------- paneles

class PanelBase(Gtk.Box):
    """Columna con título, subtítulo y barra de acciones."""

    def __init__(self, titulo: str, subtitulo: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_margin_top(16); self.set_margin_bottom(16)
        self.set_margin_start(20);  self.set_margin_end(20)
        self.append(etiqueta(titulo, "titulo"))
        self.append(etiqueta(subtitulo, "subtitulo"))
        self.barra = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.append(self.barra)
        self.datos: list = []          # datos escaneados por el panel


class PanelDashboard(PanelBase):
    def __init__(self, ventana):
        super().__init__("Panel del sistema",
                         "CPU, memoria, disco y red en tiempo real "
                         "(una muestra por segundo).")
        self.ventana = ventana
        self._red_prev = None

        def marco(g):
            m = Gtk.Frame()
            m.set_child(g)
            m.set_hexpand(True)
            return m

        vel = lambda v: f"{limpiador.format_bytes(v)}/s"  # noqa: E731
        self.cpu = Grafica("Uso de CPU", color=(0.145, 0.388, 0.922))    # azul
        self.ram = Grafica("Uso de memoria RAM", color=(0.063, 0.725, 0.506))  # verde
        self.disco = Grafica("Uso de disco (/)", color=(0.961, 0.620, 0.043))  # ámbar
        self.rx = Grafica("Red: bajada", dinamica=True, formato=vel,
                           color=(0.024, 0.714, 0.831))                  # cian
        self.tx = Grafica("Red: subida", dinamica=True, formato=vel,
                           color=(0.925, 0.282, 0.600))                  # magenta

        fila1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                        homogeneous=True)
        for g in (self.cpu, self.ram):
            fila1.append(marco(g))
        fila2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                        homogeneous=True)
        for g in (self.disco, self.rx, self.tx):
            fila2.append(marco(g))
        self.append(fila1)
        self.append(fila2)

        # ---- tarjeta de información del sistema (estilo Stacer "System")
        campos = ("Equipo", "Sistema", "Kernel", "CPU", "Núcleos",
                  "Memoria", "Tiempo encendido")
        self.infos: dict[str, Gtk.Label] = {}
        tarj = Gtk.Frame()
        caja_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for lado, valor in (("margin_top", 12), ("margin_bottom", 12),
                            ("margin_start", 14), ("margin_end", 14)):
            getattr(caja_info, f"set_{lado}")(valor)
        caja_info.append(etiqueta("Información del sistema", "titulo"))
        rejilla = Gtk.Grid(column_spacing=16, row_spacing=6)
        for i, campo in enumerate(campos):
            rejilla.attach(etiqueta(f"{campo}:", "subtitulo"), 0, i, 1, 1)
            v = etiqueta("…")
            rejilla.attach(v, 1, i, 1, 1)
            self.infos[campo] = v
        caja_info.append(rejilla)
        tarj.set_child(caja_info)
        self.append(tarj)

        # datos estáticos (no dependen del muestreo)
        self.infos["Equipo"].set_text(platform.node() or "desconocido")
        self.infos["Sistema"].set_text(os_bonito())
        self.infos["Kernel"].set_text(platform.release())
        if psutil is None:
            for c in ("CPU", "Núcleos", "Memoria"):
                self.infos[c].set_text("instala python3-psutil")
            mensaje(ventana,
                    "El módulo 'psutil' no está instalado; los gráficos de "
                    "CPU/RAM/disco/red no podrán muestrearse.\n"
                    "Instálalo con: sudo apt install python3-psutil")
        else:
            self.infos["CPU"].set_text(cpu_modelo())
            lo, fi = psutil.cpu_count(), psutil.cpu_count(logical=False)
            self.infos["Núcleos"].set_text(
                f"{lo} lógicos · {fi} físicos"
                if fi else f"{lo} lógicos")
            self.infos["Memoria"].set_text(
                f"{limpiador.format_bytes(psutil.virtual_memory().total)} de RAM · "
                f"{limpiador.format_bytes(psutil.swap_memory().total)} de swap")

        self.lbl_resumen = etiqueta("…", "resumen")
        self.append(self.lbl_resumen)
        GLib.timeout_add_seconds(1, self.muestrear)
        self.muestrear()

    def muestrear(self):
        if psutil is None:
            self.lbl_resumen.set_text(
                "psutil no disponible: instala python3-psutil para ver la monitorización.")
            return GLib.SOURCE_CONTINUE
        self.cpu.push(psutil.cpu_percent(interval=None) or 0.0)
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        self.ram.push(mem.percent)
        # disco raíz
        try:
            disco = psutil.disk_usage("/")
            self.disco.push(disco.percent)
            txt_disco = (f"Disco: {limpiador.format_bytes(disco.used)} de "
                         f"{limpiador.format_bytes(disco.total)} "
                         f"({disco.percent} %)")
        except OSError:
            self.disco.push(0.0)
            txt_disco = "Disco: no disponible"
        # red: diferencia de contadores desde la muestra anterior
        red = psutil.net_io_counters()
        bajada = subida = 0.0
        if self._red_prev is not None:
            bajada = max(0.0, red.bytes_recv - self._red_prev.bytes_recv)
            subida = max(0.0, red.bytes_sent - self._red_prev.bytes_sent)
        self._red_prev = red
        self.rx.push(bajada)
        self.tx.push(subida)
        self.lbl_resumen.set_text(
            f"RAM: {limpiador.format_bytes(mem.used)} de "
            f"{limpiador.format_bytes(mem.total)}   ·   "
            f"Swap: {limpiador.format_bytes(swap.used)} de "
            f"{limpiador.format_bytes(swap.total)} ({swap.percent} %)   ·   "
            f"{txt_disco}")
        self.infos["Tiempo encendido"].set_text(
            humaniza_duracion(time.time() - psutil.boot_time()))
        return GLib.SOURCE_CONTINUE


class PanelLimpiador(PanelBase):
    def __init__(self, ventana):
        super().__init__("Limpiador de sistema",
                         "Analiza cuánto ocupan las categorías y libera espacio. "
                         "El avance se muestra en tiempo real; lo privilegiado "
                         "se eleva con pkexec.")
        self.ventana = ventana
        self._trabajando = False
        self.casillas: dict[str, Gtk.CheckButton] = {}
        for key, titulo, _fn in limpiador.ALL_CATEGORIES:
            c = Gtk.CheckButton(label=titulo, active=True, halign=Gtk.Align.START)
            self.casillas[key] = c
            self.append(c)
        self.lbl_estado = etiqueta("Marca las categorías y pulsa Analizar.",
                                   "subtitulo")
        self.append(self.lbl_estado)
        self.progreso = Gtk.ProgressBar(hexpand=True)
        self.progreso.set_fraction(0.0)
        self.append(self.progreso)
        self.lbl_total = etiqueta("Sin analizar todavía.", "resumen")
        self.append(self.lbl_total)
        self.botones = [fila_boton("Analizar", self.al_analizar, ppal=True),
                        fila_boton("Limpiar seleccionado…", self.al_limpiar)]
        for b in self.botones:
            self.barra.append(b)

    def _seleccion(self) -> list[str]:
        return [k for k, c in self.casillas.items() if c.get_active()]

    # -------------------------------------------------- hilo con progreso

    def _set_progreso(self, texto: str, fraccion: float) -> None:
        self.lbl_estado.set_text(texto)
        self.progreso.set_fraction(fraccion)

    def _en_hilo_pasos(self, pasos, al_paso, al_terminar) -> None:
        """Ejecuta pasos [(texto, fn)] en un hilo mostrando avance real.

        Al terminar cada paso llama al_paso(i, resultado) en el hilo
        principal (resultado None significa que fn() falló, p. ej.
        pkexec cancelado), y al final al_terminar(). Mientras hay
        trabajo los botones quedan desactivados; la ventana sigue
        viva porque los diálogos de polkit necesitan el bucle.
        """
        if self._trabajando:
            return
        self._trabajando = True
        for b in self.botones:
            b.set_sensitive(False)
        total = len(pasos)

        def hilo():
            for i, (texto, fn) in enumerate(pasos):
                GLib.idle_add(self._set_progreso,
                              f"({i + 1}/{total}) {texto}…", i / total)
                try:
                    resultado = fn()
                except Exception:            # noqa: BLE001
                    resultado = None
                GLib.idle_add(self._paso_hecho, i, resultado,
                              al_paso, total)
            GLib.idle_add(self._trabajo_fin, al_terminar)

        threading.Thread(target=hilo, daemon=True).start()

    def _paso_hecho(self, i, resultado, al_paso, total):
        al_paso(i, resultado)
        self.progreso.set_fraction((i + 1) / max(total, 1))
        return GLib.SOURCE_REMOVE

    def _trabajo_fin(self, al_terminar):
        self._trabajando = False
        for b in self.botones:
            b.set_sensitive(True)
        al_terminar()
        return GLib.SOURCE_REMOVE

    # -------------------------------------------------- analizar y limpiar

    def al_analizar(self, *_):
        claves = self._seleccion()
        if not claves:
            mensaje(self.ventana, "Marca al menos una categoría.")
            return
        # etiquetas de vuelta al título base (quita tamaños anteriores)
        for key, titulo, _fn in limpiador.ALL_CATEGORIES:
            self.casillas[key].set_label(titulo)
        self.datos = []
        orden = {k: t for k, t, _fn in limpiador.ALL_CATEGORIES}
        pasos = [
            (f"Analizando: {orden[k]}",
             (lambda k=k: (limpiador.scan([k]) or [None])[0]))
            for k in claves
        ]
        self._en_hilo_pasos(
            pasos,
            al_paso=lambda i, cat: self.datos.append(cat) if cat else None,
            al_terminar=self._fin_analisis)

    def _fin_analisis(self):
        total = 0
        for cat in self.datos:
            self.casillas[cat.key].set_label(
                f"{cat.title} — {limpiador.format_bytes(cat.total)}")
            total += cat.total
        if self.datos:
            self.lbl_total.set_text(
                f"Total recuperable: {limpiador.format_bytes(total)}")
            self._set_progreso(
                f"Análisis completado: {len(self.datos)} categoría(s) "
                "con contenido.", 1.0)
        else:
            self.lbl_total.set_text(
                "Nada recuperable en las categorías marcadas. ✨")
            self._set_progreso("Análisis completado: todo limpio.", 1.0)

    def al_limpiar(self, *_):
        if self._trabajando:
            return
        if not self.datos:
            mensaje(self.ventana, "Analiza primero para dimensionar la limpieza.")
            return
        total = sum(c.total for c in self.datos)
        cuenta = {"bytes": 0, "fallo": False}

        def lanzar():
            pasos = []
            for cat in self.datos:
                def un_paso(c=cat, cuenta=cuenta):
                    cuenta["bytes"] += c.clean()
                    return c.key
                pasos.append((f"Limpiando: {cat.title}", un_paso))
            self._en_hilo_pasos(
                pasos,
                al_paso=lambda i, resultado: cuenta.__setitem__(
                    "fallo", cuenta["fallo"] or resultado is None),
                al_terminar=lambda: self._fin_limpieza(cuenta))

        confirmar(self.ventana,
                  f"Se liberarán {limpiador.format_bytes(total)}.\n¿Continuar?",
                  lanzar)

    def _fin_limpieza(self, cuenta):
        liberado, fallo = cuenta["bytes"], cuenta["fallo"]
        self.datos = []
        if fallo:
            mensaje(self.ventana,
                    f"⚠ Liberados {limpiador.format_bytes(liberado)}, pero algún "
                    "paso no se completó (¿contraseña cancelada o permisos?).",
                    Gtk.MessageType.WARNING)
        else:
            mensaje(self.ventana, f"✔ Liberados {limpiador.format_bytes(liberado)}.")
        self.al_analizar()



# --------------------------- selección múltiple en tablas y listas
# Gtk.TreeView y Gtk.ListBox en MULTIPLE: clic selecciona uno nuevo,
# Mayús+clic (Shift) marca del anterior marcado hasta aquí, Ctrl+clic
# alterna. Los botones actúan sobre TODOS los marcados de golpe.

def seleccionados_vista(vista, col, ventana, aviso):
    """Objetos de TODAS las filas marcadas en una TreeView (col = número
    de la columna que guarda el objeto o el identificador)."""
    modelo, filas = vista.get_selection().get_selected_rows()
    if not filas:
        mensaje(ventana, aviso)
        return []
    return [modelo.get_value(modelo.get_iter(ruta), col) for ruta in filas]


class PanelServicios(PanelBase):
    def __init__(self, ventana):
        super().__init__("Servicios del sistema",
                         "Inicia, detiene, activa o desactiva servicios systemd.")
        self.ventana = ventana
        self.filtro = Gtk.SearchEntry(hexpand=True)
        self.filtro.connect("search-changed", lambda *_: self.rellenar())
        self.append(self.filtro)

        # datos en TRES columnas: servicio, ¿activo?, ¿habilitado?
        cols = ["Servicio", "Activo", "Habilitado"]
        self.modelo = Gtk.ListStore(str, str, str)
        self.vista = Gtk.TreeView(model=self.modelo)
        self.vista.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            # «Activo» y «Habilitado» se pintan CON COLOR: la celda
            # usa markup Pango y el texto lleva el color dentro.
            if i in (1, 2):
                col = Gtk.TreeViewColumn(titulo, r, markup=i)
            else:
                col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i == 0)
            col.set_clickable(True)      # ordenar pulsando la cabecera
            col.set_sort_column_id(i)
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        for texto, accion in (("Iniciar", "start"), ("Detener", "stop"),
                              ("Activar en arranque", "enable"),
                              ("Desactivar del arranque", "disable")):
            self.barra.append(fila_boton(texto, lambda b, a=accion: self.al_accion(a)))
        self.barra.append(fila_boton("Actualizar lista", self.cargar, ppal=True))
        self.cargar()

    def cargar(self, *_, **__):
        def hazlo():
            self.servicios = servicios.list_services()
            return True
        def luego(_ok):
            self.rellenar()
        en_hilo(hazlo, luego, self.ventana)

    def rellenar(self):
        self.modelo.clear()
        texto = self.filtro.get_text().strip().lower()
        for s in getattr(self, "servicios", []):
            if texto and texto not in s["name"].lower():
                continue
            activo = ("<b><span foreground='#16a34a'>● Activo</span></b>"
                      if s["active"] else
                      "<span foreground='#dc2626'>○ Parado</span>")
            habilitado = ("<span foreground='#16a34a'>✔ Sí</span>"
                          if s["enabled"] else
                          "<span foreground='#94a3b8'>✖ No</span>")
            self.modelo.append([s["name"] + ".service", activo, habilitado])

    def al_accion(self, accion):
        """La acción se aplica a TODOS los servicios marcados (clic,
        Mayús+clic para rangos, Ctrl+clic para alternar)."""
        nombres = seleccionados_vista(self.vista, 0, self.ventana,
                                      "Selecciona antes uno o más servicios "
                                      "de la tabla.")
        if not nombres:
            return
        unidades = [n.removesuffix(".service") + ".service"
                    for n in nombres]
        def hazlo():
            if accion in ("start", "stop"):
                return servicios.start_many(unidades, accion == "start")
            return servicios.enable_many(unidades, accion == "enable")
        def luego(ok):
            if not ok:
                mensaje(self.ventana,
                        "La acción ha fallado (¿permisos? ¿pkexec disponible?).",
                        Gtk.MessageType.WARNING)
            self.cargar()
        confirmar(self.ventana,
                  f"¿{accion} los {len(unidades)} servicio(s) seleccionado(s)?",
                  lambda: en_hilo(hazlo, luego, self.ventana))


class PanelRepositorios(PanelBase):
    def __init__(self, ventana):
        super().__init__("Repositorios APT",
                         "Activa, desactiva, edita o elimina repositorios "
                         "(.list y deb822 .sources).")
        self.ventana = ventana
        # La fila HORIZONTAL de botones no cabe: son nueve con textos
        # largos y estiraban la ventana. En su lugar, una REJILLA de
        # 3 columnas homogéneas (3 filas compactas). El resto de
        # paneles sigue usando la fila horizontal.
        self.remove(self.barra)
        self.barra = Gtk.Grid(row_spacing=8, column_spacing=8)
        self.barra.set_column_homogeneous(True)
        self.append(self.barra)          # la rejilla vuelve al panel
        # datos en columnas (como el panel clásico): estado, tipo, uri, …
        cols = ["Estado", "Tipo", "URI", "Suite(s)", "Componentes", "Fichero"]
        self.modelo = Gtk.ListStore(str, str, str, str, str, str, object)
        self.vista = Gtk.TreeView(model=self.modelo)
        self.vista.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            # «Activo»/«Inactivo» con color, igual que Servicios y Red:
            # la celda usa markup Pango y el texto lleva el color dentro.
            if i == 0:
                col = Gtk.TreeViewColumn(titulo, r, markup=i)
            else:
                col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i == 2)
            col.set_clickable(True)
            col.set_sort_column_id(i)
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        self.botones = [
            fila_boton("Activar", lambda *_: self.cambiar(True)),
            fila_boton("Desactivar", lambda *_: self.cambiar(False)),
            fila_boton("Editar…", self.editar),
            fila_boton("Eliminar…", self.eliminar),
            fila_boton("Convertir todos los .list a .sources…", self.convertir),
            fila_boton("Analizar y desactivar caídos…", self.analizar),
            fila_boton("Quitar repetidos…", self.limpiar_repetidos),
            fila_boton("Sanear Signed-By…", self.firmar_signedby),
            fila_boton("Recomendados…", self._alternar_recos),
        ]
        for i, b in enumerate(self.botones):
            b.set_hexpand(True)
            self.barra.attach(b, i % 3, i // 3, 1, 1)
        # información en directo del análisis de repositorios:
        # en su propia fila, debajo de los botones, con color llamativo
        self.lbl_analisis = Gtk.Label(halign=Gtk.Align.START, hexpand=True,
                                      xalign=0,
                                      ellipsize=Pango.EllipsizeMode.END)
        self.lbl_analisis.set_css_classes(["analisis"])
        self.lbl_analisis.set_margin_top(6)
        self.lbl_analisis.set_margin_bottom(2)
        self.insert_child_after(self.lbl_analisis, self.barra)
        self._recargando = False

        # ---- editor EN LÍNEA (sin ventana flotante) ----
        # En X11, las ventanas secundarias de GTK 4 (Dialog o Window, aún
        # sin modal) pierden el foco de teclado en algunos gestores: el
        # teclado escribe "al vacío", IBus acumula eventos sin consumir y
        # suelta el aviso "Events queue growing too big". Al editar dentro
        # de la propia ventana principal el teclado funciona siempre,
        # igual que en los buscadores de las otras pestañas.
        self.campos_edit: dict[str, Gtk.Entry] = {}
        self.lbls_edit: dict[str, Gtk.Label] = {}
        self._src_edit = None
        self.frm_edit = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.frm_edit.set_margin_top(10)
        # la caja SIEMPRE visible; lo que se oculta es su marco:
        # un Gtk.Frame visible dibuja el borde aunque el hijo esté
        # oculto (los «rectángulos vacíos» al pie del panel venían
        # de ocultar la caja y dejar el marco pintado)
        self.frm_edit.append(etiqueta("Editar repositorio", "titulo"))
        self.lbl_edit_info = etiqueta("", "subtitulo")
        self.frm_edit.append(self.lbl_edit_info)
        rejilla_edit = Gtk.Grid(column_spacing=10, row_spacing=8)
        for i, nombre in enumerate(("URI", "Suite(s)", "Componentes",
                                    "Arquitecturas [amd64…]",
                                    "Opciones [arch=… signed-by=…]")):
            lbl = etiqueta(nombre, "subtitulo")
            rejilla_edit.attach(lbl, 0, i, 1, 1)
            e = Gtk.Entry(hexpand=True)
            self.campos_edit[nombre] = e
            self.lbls_edit[nombre] = lbl
            rejilla_edit.attach(e, 1, i, 1, 1)
        self.frm_edit.append(rejilla_edit)
        fila_edit = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                           halign=Gtk.Align.END)
        fila_edit.append(fila_boton("Descartar cambios", self._ocultar_editor))
        fila_edit.append(fila_boton("Guardar cambios", self._guardar_editor,
                                    ppal=True))
        self.frm_edit.append(fila_edit)
        self.marco_edit = Gtk.Frame()
        self.marco_edit.add_css_class("editor")
        self.marco_edit.set_child(self.frm_edit)
        self.marco_edit.set_visible(False)   # oculto hasta que se pida
        self.append(self.marco_edit)

        # ---- catálogo de RECOMENDADOS (marco en línea) ----
        self.frm_recos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                 spacing=8)
        self.frm_recos.set_margin_top(10)
        self.frm_recos.append(etiqueta("Repositorios recomendados", "titulo"))
        self.frm_recos.append(etiqueta(
            "Catálogo de repositorios oficiales o PPA habituales (Firefox, "
            "Google Chrome, Vivaldi, LibreOffice). Los que ya tienes "
            "aparecen marcados; el resto se añade con un clic.",
            "subtitulo"))
        self.lst_recos = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.lst_recos.set_show_separators(True)
        self.lst_recos.add_css_class("recos")
        self.frm_recos.append(self.lst_recos)
        self.marco_recos = Gtk.Frame()
        self.marco_recos.add_css_class("editor")
        self.marco_recos.set_child(self.frm_recos)
        self.marco_recos.set_visible(False)  # oculto hasta que se pida
        self.append(self.marco_recos)

        self.cargar()

    def cargar(self, *_, **__):
        """Recarga solo la lista: sin insensibilizar la ventana, de modo
        que no hay parpadeo; se desactivan los botones un instante."""
        if self._recargando:
            return
        self._recargando = True
        # el progreso se cuenta donde el análisis: en la etiqueta ámbar
        self.lbl_analisis.set_text("Actualizando la lista de repositorios…")
        def hazlo():
            self.repos = repositorios.get_source_list()
            return True
        def luego(_ok):
            self._recargando = False
            self._rellenar_lista()
            activos = sum(1 for r in getattr(self, "repos", [])
                          if r.is_active)
            self.lbl_analisis.set_text(
                f"✔ {len(self.repos)} repositorios "
                f"({activos} activos, {len(self.repos) - activos} inactivos).")
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def actualizar(self, *_):
        """«Actualizar lista»: ejecuta 'apt-get update' con permisos de
        administrador (por la pasarela polkit) y va pintando cada línea
        de progreso de apt, Obj:, Des:, Err:…, en la etiqueta ámbar,
        debajo de la fila de botones. Al terminar recarga la tabla y
        MUESTRA los avisos de apt (W:/E:/N:) que hubo; los de
        arquitectura («no admite la arquitectura i386») se corrigen
        solos (ver saneo_arquitecturas)."""
        self.lbl_analisis.set_text("Ejecutando 'apt-get update'…")
        avisos: list[str] = []
        def progreso(linea):
            linea = linea.strip()
            if linea:
                GLib.idle_add(self.lbl_analisis.set_text, linea)
        def hazlo():
            return repositorios.apt_update(progreso, avisos)
        def luego(ok):
            self.lbl_analisis.set_text(
                "✔ Lista de paquetes actualizada." if ok else
                "✖ 'apt-get update' falló (ejecútalo en un terminal "
                "para ver el error).")
            self.ventana.toast(
                "✔ Lista de paquetes actualizada." if ok else
                "✖ No se pudo actualizar la lista de paquetes.")
            mostrar_avisos_update(self.ventana, avisos)
            if ok:
                saneo_arquitecturas(self.ventana, avisos,
                                    bloquear=self.botones)
            self.cargar()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def _rellenar_lista(self):
        """Pinta (repinta) la tabla de repositorios con el orden activo."""
        self.modelo.clear()
        repos = list(getattr(self, "repos", []))
        for r in repos:
            # .list (formato de una línea) o .sources (estrofas deb822)
            tipo = r.file_path.suffix or "—"
            estado = ("<span foreground='#16a34a'>✔ Activo</span>"
                      if r.is_active else
                      "<span foreground='#dc2626'>✖ Inactivo</span>")
            self.modelo.append([
                estado,
                tipo, r.uri, r.suites, r.components,
                str(r.file_path), r])

    def _seleccionado(self):
        # El panel está en modo MULTIPLE: get_selected() NO devuelve
        # nada válido ahí (GTK 4 devuelve siempre «ninguna fila»), así
        # que se lee la lista de filas marcadas y se toma la primera.
        modelo, filas = self.vista.get_selection().get_selected_rows()
        if not filas:
            mensaje(self.ventana, "Selecciona antes un repositorio de la tabla.")
            return None
        return modelo.get_value(modelo.get_iter(filas[0]), 6)

    def cambiar(self, activo):
        """Activa/desactiva TODOS los repositorios marcados (Mayús+clic
        para rangos). Cada cambio es una escritura de fichero, pero la
        contraseña solo se pide una vez por sesión (auth_admin_keep)."""
        srcs = seleccionados_vista(self.vista, 6, self.ventana,
                                   "Selecciona antes uno o más repositorios "
                                   "de la tabla.")
        if not srcs:
            return
        verbo = "Activar" if activo else "Desactivar"
        def hazlo():
            return sum(bool(repositorios.set_status(s, activo)) for s in srcs)
        def luego(ok):
            if not ok:
                mensaje(self.ventana, "No se pudo modificar el repositorio.",
                        Gtk.MessageType.WARNING)
            self.ventana.toast(f"{verbo}dos: {ok} de {len(srcs)} "
                               "(recuerda 'sudo apt update').")
            self.cargar()
        confirmar(self.ventana,
                  f"¿{verbo.lower()} los {len(srcs)} repositorio(s) "
                  "seleccionado(s)?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def analizar(self, *_):
        """Comprueba qué URIs de repositorios ACTIVOS responden y ofrece
        desactivar las caídas (no se borra nada: solo comentar o marcar
        Enabled: no). Mientras tanto, la barra va contando en directo
        qué URI se está comprobando (cada server caído agota un timeout)."""
        activos = [r for r in getattr(self, "repos", []) if r.is_active]
        if not activos:
            mensaje(self.ventana, "No hay repositorios activos que analizar.")
            return
        estado = {"i": 0}
        t0 = time.time()
        self.lbl_analisis.set_text(
            f"Analizando {len(activos)} repositorios activos "
            "(hasta 6 s por cada uno que no responda)…")
        def progreso(uri):
            estado["i"] += 1
            texto = f"Comprobando {estado['i']}/{len(activos)}: {uri}"
            GLib.idle_add(self.lbl_analisis.set_text, texto)
            return _url_ok(uri)
        def hazlo():
            return [r for r in activos if not progreso(r.uri)]
        def luego(caidos):
            dt = time.time() - t0
            if not caidos:
                self.lbl_analisis.set_text(
                    f"✔ {len(activos)} repositorios comprobados en "
                    f"{dt:.0f} s: todos responden.")
                self.ventana.toast(
                    "✔ Todos los repositorios activos responden.")
                return
            self.lbl_analisis.set_text(
                f"{len(activos)} comprobados en {dt:.0f} s · "
                f"sin responder: {len(caidos)}")
            lista = "\n".join(f"  ·  {r.uri}" for r in caidos)
            def desactivar():
                self.lbl_analisis.set_text("Desactivando los caídos…")
                def hazlo2():
                    return sum(bool(repositorios.set_status(r, False))
                               for r in caidos)
                def luego2(ok):
                    self.lbl_analisis.set_text(
                        f"✔ {ok} de {len(caidos)} repositorios caídos "
                        "desactivados.")
                    self.ventana.toast(
                        f"{ok} de {len(caidos)} repositorios caídos "
                        "desactivados (recuerda 'sudo apt update').")
                    self.cargar()
                en_hilo_ligero(hazlo2, luego2, bloquear=self.botones)
            confirmar(self.ventana,
                      "Estos repositorios no responden:\n" + lista +
                      "\n\n¿Desactivarlos?",
                      desactivar)
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def limpiar_repetidos(self, *_):
        """Detecta repositorios activos duplicados (misma URI, suites y
        componentes, ignorando mayúsculas y barras finales; deb y deb-src
        se consideran distintos) y ofrece eliminar las copias sobrantes.
        Conserva la primera copia de cada grupo y NO toca las comentadas.
        Todas las escrituras se agrupan en una sola elevación (un solo
        pedido de contraseña por tanda)."""
        grupos = repositorios.find_duplicates(getattr(self, "repos", []))
        if not grupos:
            self.lbl_analisis.set_text(
                "✔ No hay repositorios activos duplicados.")
            self.ventana.toast("✔ No hay repositorios activos duplicados.")
            return
        sobrantes = sum(len(g) - 1 for g in grupos.values())
        descripcion = "\n".join(
            f"  ·  {g[0].uri} {g[0].suites} "
            f"{g[0].components} (x{len(g)})"
            for g in grupos.values())
        self.lbl_analisis.set_text(
            f"{len(grupos)} grupos de duplicados · "
            f"{sobrantes} entradas sobrantes.")
        def hazlo():
            return len(repositorios.remove_duplicates(self.repos))
        def luego(n):
            self.lbl_analisis.set_text(
                f"✔ {n} entradas duplicadas eliminadas.")
            self.ventana.toast(
                f"✔ {n} entradas duplicadas eliminadas "
                "(recuerda 'sudo apt update').")
            self.cargar()
        confirmar(self.ventana,
                  "Estos repositorios están repetidos:\n" + descripcion +
                  f"\n\n¿Eliminar las {sobrantes} copias sobrantes "
                  "(se conserva la primera de cada grupo)?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                          bloquear=self.botones))

    def firmar_signedby(self, *_):
        """Añade 'Signed-By:' a las estrofas .sources que no lo declaran
        (el aviso de apt: «Hace falta «Signed-By» en la entrada
        sources.list(5)»). Para cada una usa la clave detectada por
        nombre en los directorios de llaveros (/etc/apt/keyrings,
        /usr/share/keyrings, /etc/apt/trusted.gpg.d) o, si no aparece
        ninguna, el llavero global /etc/apt/trusted.gpg, que es donde
        está la clave que apt YA usa para ese repo: la operación no
        cambia qué claves acepta apt, solo lo explicita, y silencia
        el aviso. Todas las escrituras van en UNA sola elevación.
        Sin diálogo de confirmación (a petición de Esteban): solo
        explicita claves que ya se usan, no cambia la seguridad."""
        self.lbl_analisis.set_text("Saneando estrofas sin Signed-By…")
        def hazlo():
            # análisis y saneo SEGUIDOS en un solo hilo, sin
            # preguntar (a petición de Esteban): solo explicita
            # claves que apt ya usa, no cambia la seguridad
            hechos, omitidas = repositorios.sanear_signedby(
                sources=getattr(self, "repos", []))
            # lo que sigue sin clave tras la tanda (solo posible
            # si no hay ni llavero con nombre ni trusted.gpg)
            queda = len(repositorios.find_missing_signedby())
            return (len(hechos), len(omitidas), queda)
        def luego(res):
            hechos, omitidas, queda = res
            if hechos == 0 and omitidas == 0 and queda == 0:
                self.lbl_analisis.set_text(
                    "✔ Ninguna estrofa .sources necesita Signed-By.")
                self.ventana.toast(
                    "✔ Todas las estrofas .sources declaran su clave.")
                return
            detalle = ""
            if omitidas:
                detalle = f" · omitidas: {omitidas}"
            if queda:
                detalle += f" · quedan {queda} sin clave"
            self.lbl_analisis.set_text(
                f"✔ Signed-By añadido a {hechos} estrofa(s)"
                + detalle
                + " (recuerda 'sudo apt update').")
            self.ventana.toast(
                f"✔ Signed-By saneado en {hechos} estrofa(s).")
            self.cargar()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def editar(self, *_):
        """Rellena y muestra el editor EN LÍNEA con los datos del
        repositorio seleccionado. El editor vive en la propia ventana
        principal: las ventanas flotantes de GTK 4 pierden el foco de
        teclado en algunos gestores de X11 (los eventos de IBus quedan
        sin consumir y su cola crece: "Events queue growing too big").
        Escribir no requiere permisos: pkexec solo entra al guardar.

        El campo «Arquitecturas [amd64…]» añade o modifica la
        arquitectura del repositorio (petición de Esteban): la línea
        'Architectures:' en estrofas .sources o la opción arch= en
        .list; si se deja VACÍO, la declaración se elimina y apt
        vuelve a pedir todas las arquitecturas del sistema."""
        src = self._seleccionado()
        if src is None:
            return
        self._src_edit = src
        es_list = src.file_path.suffix != ".sources"
        valores = {
            "URI": src.uri,
            "Suite(s)": src.suites,
            "Componentes": src.components,
            "Arquitecturas [amd64…]":
                repositorios.arquitecturas_de(src),
            "Opciones [arch=… signed-by=…]": src.options if es_list else "",
        }
        for nombre, campo in self.campos_edit.items():
            campo.set_text(valores.get(nombre, ""))
            visible = nombre != "Opciones [arch=… signed-by=…]" or es_list
            campo.set_visible(visible)
            self.lbls_edit[nombre].set_visible(visible)
        formato = ".list (una línea)" if es_list else ".sources (estrofa deb822)"
        estado = "activo" if src.is_active else "inactivo"
        self.lbl_edit_info.set_text(
            f"{src.file_path}\n{formato} · repositorio {estado}")
        self.marco_edit.set_visible(True)
        enfocar(self.campos_edit["URI"], self.ventana)

    def _ocultar_editor(self, *_):
        self._src_edit = None
        self.marco_edit.set_visible(False)

    def _guardar_editor(self, *_):
        """Guarda el editor en línea y recarga solo la lista."""
        src = getattr(self, "_src_edit", None)
        if src is None:
            return
        vals = {n: e.get_text() for n, e in self.campos_edit.items()
                if e.get_visible()}
        def hazlo():
            return repositorios.edit_source(
                src, vals["URI"], vals["Suite(s)"],
                vals["Componentes"],
                vals.get("Opciones [arch=… signed-by=…]"),
                arquitecturas=vals.get(
                    "Arquitecturas [amd64…]", ""))
        def luego(ok):
            if not ok:
                mensaje(self.ventana,
                        "No se pudo guardar el repositorio "
                        "(¿URI o suite vacía?).",
                        Gtk.MessageType.WARNING)
            else:
                arq = vals.get("Arquitecturas [amd64…]", "").strip()
                self.ventana.toast(
                    f"Repositorio guardado (arquitecturas: "
                    f"{arq if arq else 'ninguna declarada'}). "
                    "Recuerda 'sudo apt update'.")
            self._ocultar_editor()
            self.cargar()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def _alternar_recos(self, *_):
        """Muestra u oculta el catálogo de repositorios recomendados."""
        if self.marco_recos.get_visible():
            self.marco_recos.set_visible(False)
        else:
            self._rellenar_recos()
            self.marco_recos.set_visible(True)

    def _rellenar_recos(self):
        """Repinta el catálogo con el estado real de cada recomendado."""
        hijo = self.lst_recos.get_first_child()
        while hijo:
            sig = hijo.get_next_sibling()
            self.lst_recos.remove(hijo)
            hijo = sig
        for rec in repositorios.recomendados():
            fila = Gtk.ListBoxRow(selectable=False, activatable=False)
            caja = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            caja.append(Gtk.Label(
                label=f"{rec['nombre']} — {rec['desc']}",
                hexpand=True, xalign=0, wrap=True))
            if rec.get("presente"):
                caja.append(etiqueta("✔ ya añadido", "estado-ok"))
                caja.append(fila_boton(
                    "Quitar…",
                    lambda *_, r=rec: self._quitar_recomendado(r)))
            else:
                caja.append(fila_boton(
                    "Añadir…",
                    lambda *_, r=rec: self._anadir_recomendado(r)))
            fila.set_child(caja)
            self.lst_recos.append(fila)

    def _anadir_recomendado(self, rec):
        # añade un recomendado con confirmación y una sola elevación.
        # El módulo devuelve (ok, detalle): si falla, el mensaje enseña
        # el MOTIVO real (stderr del guion elevado), no un "¿sin red?"
        # genérico que escondía los errores verdaderos.
        def hazlo():
            return repositorios.add_recomendado(rec)
        def luego(res):
            ok, detalle = res
            if ok:
                self.ventana.toast(
                    "✔ Repositorio «{}» añadido "
                    "(recuerda 'sudo apt update').".format(rec["nombre"]))
            else:
                mensaje(self.ventana,
                        "No se pudo añadir «{}»:\n{}".format(
                            rec["nombre"], detalle or "causa desconocida"),
                        Gtk.MessageType.WARNING)
            self._rellenar_recos()
            self.cargar()
        confirmar(self.ventana,
                  "¿Añadir «{}» a tus listas de repositorios?".format(
                      rec["nombre"]),
                  lambda: en_hilo(hazlo, luego, self.ventana))

    def _quitar_recomendado(self, rec):
        # quita un recomendado ya añadido: borra sus ficheros de
        # fuentes de apt y su clave de firma, con confirmación y una
        # sola elevación (igual que añadir, pero al revés).
        def hazlo():
            return repositorios.remove_recomendado(rec)
        def luego(res):
            ok, detalle = res
            if ok:
                self.ventana.toast(
                    "✔ Repositorio «{}» eliminado "
                    "(recuerda 'sudo apt update').".format(rec["nombre"]))
            else:
                mensaje(self.ventana,
                        "No se pudo quitar «{}»:\n{}".format(
                            rec["nombre"], detalle or "causa desconocida"),
                        Gtk.MessageType.WARNING)
            self._rellenar_recos()
            self.cargar()
        confirmar(self.ventana,
                  "¿Quitar «{}» de tus listas de repositorios?\n"
                  "Se borrarán sus ficheros de fuentes y su clave "
                  "de firma.".format(rec["nombre"]),
                  lambda: en_hilo(hazlo, luego, self.ventana))

    def eliminar(self, *_):
        """Elimina TODOS los repositorios marcados, con confirmación."""
        srcs = seleccionados_vista(self.vista, 6, self.ventana,
                                   "Selecciona antes uno o más repositorios "
                                   "de la tabla.")
        if not srcs:
            return
        def hazlo():
            return sum(bool(repositorios.remove(s)) for s in srcs)
        def luego(ok):
            if not ok:
                mensaje(self.ventana, "No se pudo eliminar el repositorio.",
                        Gtk.MessageType.WARNING)
            self.ventana.toast(f"Eliminados: {ok} de {len(srcs)}.")
            self.cargar()
        confirmar(self.ventana,
                  f"¿Eliminar las entradas de los {len(srcs)} repositorio(s) "
                  "seleccionado(s)?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def convertir(self, *_):
        def hazlo():
            return repositorios.convert_all_lists()
        def luego(hechos):
            if hechos:
                mensaje(self.ventana,
                        f"✔ Convertidos {len(hechos)} ficheros .list a "
                        ".sources: los .list originales se han eliminado.")
            else:
                mensaje(self.ventana,
                        "No hay ficheros .list con entradas que convertir.")
            self.cargar()
        confirmar(self.ventana,
                  "Se convertirán los .list al formato deb822 (.sources)\n"
                  "y los .list originales se ELIMINARÁN al quedar sustituidos.\n\n"
                  "¿Continuar?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))
class PanelProcesos(PanelBase):
    def __init__(self, ventana):
        super().__init__("Procesos",
                         "Monitor en vivo (cada 2 segundos). "
                         "Termina procesos con pkexec si no son tuyos.")
        self.ventana = ventana
        self.filtro = Gtk.SearchEntry(hexpand=True, placeholder_text="Regex o texto…")
        self.filtro.connect("search-changed", lambda *_: self.rellenar())
        self.append(self.filtro)
        self.lbl_aviso = etiqueta("", "subtitulo")
        self.append(self.lbl_aviso)

        cols = ["PID", "CPU %", "MEM %", "RAM", "Usuario", "Comando"]
        self.modelo = Gtk.ListStore(int, str, str, str, str, str)
        self.vista = Gtk.TreeView(model=self.modelo)
        self.vista.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)

        def cmp_num(modelo, a, b, i):
            """Orden numérico para columnas de texto («2.5», «1,2 GiB»)."""
            def f(it):
                m = re.match(r"-?[\d.,]+", str(modelo.get_value(it, i)))
                return float(m.group(0).replace(",", ".")) if m else 0.0
            return (f(a) > f(b)) - (f(a) < f(b))

        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i == 5)
            col.set_clickable(True)      # ordenar pulsando la cabecera
            col.set_sort_column_id(i)
            if i in (1, 2, 3):           # numéricas guardadas como texto
                self.modelo.set_sort_func(i, cmp_num, i)
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        self.chk_forzar = Gtk.CheckButton(label="Forzar (kill -9)", halign=Gtk.Align.START)
        self.barra.append(fila_boton("Terminar proceso…", self.terminar, ppal=True))
        self.barra.append(self.chk_forzar)
        self._cargando = False
        GLib.timeout_add_seconds(2, self.cargar)
        self.cargar()

    def cargar(self, *_):
        # hilo ligero: sin insensibilizar la ventana cada 2 segundos
        if self._cargando:
            return GLib.SOURCE_CONTINUE
        self._cargando = True
        def hazlo():
            self.procs = procesos.get_processes()
            return True
        def luego(_ok):
            self._cargando = False
            # si la pestaña no está a la vista no se repinta: menos ruido
            # de eventos y cero trabajo de GTK cuando nadie mira
            if self.get_mapped():
                self.rellenar()
        en_hilo_ligero(hazlo, luego)
        return GLib.SOURCE_CONTINUE

    def rellenar(self):
        # los procesos marcados NO se desmarcan al refrescar la tabla
        # (cada 2 s): se recuerdan sus PID y se marcan otra vez tras
        # repintar. Las filas nuevas aparecen sin marcar, y las que ya
        # no existen se pierden solas.
        sel = self.vista.get_selection()
        pids_marcados = set()
        modelo, filas = sel.get_selected_rows()
        for ruta in filas:
            pids_marcados.add(modelo.get_value(modelo.get_iter(ruta), 0))
        self.modelo.clear()
        patron = self.filtro.get_text().strip()
        datos = []
        pid_busqueda = None
        if patron.isdigit():
            pid_busqueda = int(patron)
        for pr in getattr(self, "procs", []):
            if not patron:
                datos.append(pr)
            elif pid_busqueda is not None and pr.pid == pid_busqueda:
                datos.append(pr)
            elif pid_busqueda is None:
                try:
                    if re.search(patron, pr.cmd):
                        datos.append(pr)
                except re.error:
                    if patron in pr.cmd:
                        datos.append(pr)
        datos.sort(key=lambda p: p.pcpu, reverse=True)
        for pr in datos[:400]:     # tope razonable de filas
            self.modelo.append([pr.pid, f"{pr.pcpu:.1f}", f"{pr.pmem:.1f}",
                                limpiador.format_bytes(pr.rss), pr.uname, pr.cmd])
        it = self.modelo.get_iter_first()
        while it is not None:
            if self.modelo.get_value(it, 0) in pids_marcados:
                sel.select_iter(it)
            it = self.modelo.iter_next(it)
        if not datos:
            motivo = getattr(procesos, "ULTIMO_ERROR", "") or "ningún proceso coincide con el filtro"
            self.lbl_aviso.set_text(f"No hay procesos que mostrar: {motivo}.")
        else:
            self.lbl_aviso.set_text("")

    def terminar(self, *_):
        """Termina TODOS los procesos marcados: los tuyos con kill
        directo y el resto en UNA sola elevación (Mayús+clic para
        rangos, casilla «Forzar» para kill -9)."""
        pids = seleccionados_vista(self.vista, 0, self.ventana,
                                  "Selecciona antes uno o más procesos "
                                  "de la tabla.")
        if not pids:
            return
        def hazlo():
            return procesos.kill_many(pids,
                                       force=self.chk_forzar.get_active())
        def luego(ok):
            if ok < len(pids):
                mensaje(self.ventana,
                        f"No se pudieron terminar {len(pids) - ok} de "
                        f"{len(pids)} procesos.",
                        Gtk.MessageType.WARNING)
            self.cargar()
        confirmar(self.ventana,
                  f"¿Terminar {len(pids)} proceso(s) seleccionado(s)?",
                  lambda: en_hilo(hazlo, luego, self.ventana))


class PanelInicio(PanelBase):
    def __init__(self, ventana):
        super().__init__("Programas de inicio",
                         "Gestiona las aplicaciones que arrancan con tu sesión "
                         "(.config/autostart).")
        self.ventana = ventana
        cols = ["Nombre", "Comando", "Estado"]
        self.modelo = Gtk.ListStore(str, str, str, object)
        self.vista = Gtk.TreeView(model=self.modelo)
        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i == 1)
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        self.barra.append(fila_boton("Activar", lambda *_: self.cambiar(True)))
        self.barra.append(fila_boton("Desactivar", lambda *_: self.cambiar(False)))
        self.barra.append(fila_boton("Eliminar…", self.eliminar))
        self.barra.append(fila_boton("Añadir…", self.anadir))
        self.barra.append(fila_boton("Actualizar lista", self.cargar, ppal=True))
        self.cargar()

    def cargar(self, *_, **__):
        def hazlo():
            self.apps = inicio.load_apps()
            return True
        def luego(_ok):
            self.modelo.clear()
            for app in self.apps:
                self.modelo.append([
                    app.name, app.exec_,
                    "Activo" if app.enabled else "Desactivado", app])
        en_hilo_ligero(hazlo, luego)

    def _seleccionado(self):
        modelo, it = self.vista.get_selection().get_selected()
        if it is None:
            mensaje(self.ventana, "Selecciona antes una aplicación de la tabla.")
            return None
        return modelo.get_value(it, 3)

    def cambiar(self, valor):
        app = self._seleccionado()
        if app is None:
            return
        def hazlo():
            return inicio.set_enabled(app, valor)
        def luego(ok):
            if not ok:
                mensaje(self.ventana, "No se pudo modificar la entrada de inicio.",
                        Gtk.MessageType.WARNING)
            self.cargar()
        en_hilo(hazlo, luego, self.ventana)

    def eliminar(self, *_):
        app = self._seleccionado()
        if app is None:
            return
        def hazlo():
            return inicio.delete(app)
        def luego(_ok):
            self.cargar()
        confirmar(self.ventana,
                  f"¿Borrar la entrada «{app.name}» de tu carpeta de inicio?",
                  lambda: en_hilo(hazlo, luego, self.ventana))

    def anadir(self, *_):
        """Editor EN LÍNEA (ver nota en PanelRepositorios.editar): en X11
        las ventanas flotantes de GTK 4 pierden el teclado en algunos
        gestores; aquí los campos viven en la ventana principal."""
        if getattr(self, "_frm_anadir", None) is None:
            self._e_nombre = Gtk.Entry(hexpand=True,
                                       placeholder_text="Nombre visible")
            self._e_comando = Gtk.Entry(hexpand=True,
                                        placeholder_text="Comando a ejecutar")
            rejilla = Gtk.Grid(column_spacing=10, row_spacing=8)
            rejilla.attach(etiqueta("Nombre", "subtitulo"), 0, 0, 1, 1)
            rejilla.attach(self._e_nombre, 1, 0, 1, 1)
            rejilla.attach(etiqueta("Comando", "subtitulo"), 0, 1, 1, 1)
            rejilla.attach(self._e_comando, 1, 1, 1, 1)
            fila = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                           halign=Gtk.Align.END)
            fila.append(fila_boton("Descartar", self._ocultar_anadir))
            fila.append(fila_boton("Añadir entrada", self._guardar_anadir,
                                   ppal=True))
            frm = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            frm.set_margin_top(10)
            frm.append(etiqueta("Nueva entrada de inicio", "titulo"))
            frm.append(rejilla)
            frm.append(fila)
            marco = Gtk.Frame()
            marco.add_css_class("editor")
            marco.set_child(frm)
            self._frm_anadir = marco
            self.append(marco)
        self._e_nombre.set_text("")
        self._e_comando.set_text("")
        self._frm_anadir.set_visible(True)
        enfocar(self._e_nombre, self.ventana)

    def _ocultar_anadir(self, *_):
        self._frm_anadir.set_visible(False)

    def _guardar_anadir(self, *_):
        nombre = self._e_nombre.get_text().strip()
        comando = self._e_comando.get_text().strip()
        if not nombre or not comando:
            mensaje(self.ventana,
                    "El nombre y el comando no pueden quedarse vacíos.")
            return
        inicio.add_app(nombre, comando)
        self._ocultar_anadir()
        self.cargar()



class PanelDiscos(PanelBase):
    """Dispositivos de bloque y puntos de montaje: tabla con lsblk/psutil,
    espacio usado/libre y botón «Expulsar» para unidades extraíbles USB."""

    def __init__(self, ventana):
        super().__init__("Discos y montajes",
                         "Dispositivos de bloque detectados, su punto de "
                         "montaje, sistema de ficheros y espacio. Las "
                         "unidades extraíbles (USB) pueden expulsarse.")
        self.ventana = ventana
        self.filtro = Gtk.SearchEntry(hexpand=True,
                                      placeholder_text="Filtrar por nombre o montaje…")
        self.filtro.connect("search-changed", lambda *_: self.rellenar())
        self.append(self.filtro)

        cols = ["Dispositivo", "Punto de montaje", "FS", "Tamaño",
                "Usado", "Libre", "%", "Tipo"]
        self.modelo = Gtk.ListStore(str, str, str, str, str, str, str, str,
                                      object)
        self.vista = Gtk.TreeView(model=self.modelo)
        self.vista.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i in (0, 1))
            col.set_clickable(True)
            col.set_sort_column_id(i)
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        self.barra.append(fila_boton("TRIM seleccionado…", self.trim))
        self.barra.append(fila_boton("Expulsar seleccionado…",
                                     self.expulsar, ppal=True))
        self.barra.append(fila_boton("Actualizar lista", self.cargar, ppal=True))
        self.cargar()

    def cargar(self, *_, **__):
        def hazlo():
            self.discos = discos.get_discos()
            return True
        def luego(_ok):
            self.rellenar()
        en_hilo_ligero(hazlo, luego)

    def rellenar(self):
        self.modelo.clear()
        texto = self.filtro.get_text().strip().lower()
        for d in getattr(self, "discos", []):
            if texto and texto not in d.nombre.lower() \
                    and texto not in d.punto_montaje.lower():
                continue
            tipo = "🔌 USB extraíble" if d.extraible else d.tipo
            if d.trim_soportado:
                tipo += " ✂ TRIM"
            if d.modelo:
                tipo += f" ({d.modelo})"
            self.modelo.append([
                d.nombre,
                d.punto_montaje or "—",
                d.fstype,
                limpiador.format_bytes(d.tamano) if d.tamano else "—",
                limpiador.format_bytes(d.usado) if d.usado else "—",
                limpiador.format_bytes(d.libre) if d.libre else "—",
                f"{d.porcentaje:.0f} %",
                tipo,
                d,
            ])

    def trim(self, *_):
        """Ejecuta fstrim -v sobre los puntos de montaje seleccionados que
        soporten TRIM (SSDs). Una sola elevación pkexec para todos."""
        sel = seleccionados_vista(self.vista, 8, self.ventana,
                                 "Selecciona antes una unidad de la tabla.")
        if not sel:
            return
        trimeables = [d for d in sel if d.trimeable]
        if not trimeables:
            mensaje(self.ventana,
                    "Ninguna de las filas seleccionadas soporta TRIM o "
                    "está montada. Solo los SSD/USB con TRIM lo admiten.",
                    Gtk.MessageType.WARNING)
            return
        montajes = ", ".join(d.punto_montaje for d in trimeables)
        def hazlo():
            resultados = [discos.hacer_trim(d) for d in trimeables]
            return resultados
        def luego(resultados):
            ok = sum(1 for r, _s, _b in resultados if r)
            total_trim = sum(b for r, _s, b in resultados if r)
            if ok:
                detalle = "; ".join(
                    f"{d.punto_montaje}: {limpiador.format_bytes(b)} trimmeados"
                    for d, (r, _s, b) in zip(trimeables, resultados) if r and b)
                self.ventana.toast(
                    f"✔ TRIM en {ok} unidad(es) — "
                    f"{limpiador.format_bytes(total_trim)} liberados.")
                if detalle:
                    print(f"TRIM: {detalle}", file=sys.stderr)
            else:
                errores = "; ".join(s for r, s, _b in resultados if not r)
                mensaje(self.ventana,
                        f"No se pudo hacer TRIM:\n{errores}",
                        Gtk.MessageType.WARNING)
            self.cargar()
        confirmar(self.ventana,
                  f"¿Ejecutar TRIM (fstrim) en {len(trimeables)} "
                  f"unidad(es)?\n{montajes}\n\nLibera bloques no usados "
                  "en SSDs; tarda unos segundos.",
                  lambda: en_hilo(hazlo, luego, self.ventana))

    def expulsar(self, *_):
        sel = seleccionados_vista(self.vista, 8, self.ventana,
                                 "Selecciona antes una unidad extraíble "
                                 "de la tabla.")
        if not sel:
            return
        extraibles = [d for d in sel if d.expulsable]
        if not extraibles:
            mensaje(self.ventana,
                    "Ninguna de las filas seleccionadas es una unidad "
                    "extraíble montada. Solo se pueden expulsar discos "
                    "USB conectados y montados.",
                    Gtk.MessageType.WARNING)
            return
        nombres = ", ".join(d.nombre for d in extraibles)
        def hazlo():
            return sum(1 for d in extraibles if discos.expulsar(d))
        def luego(ok):
            if ok:
                self.ventana.toast(f"✔ Expulsadas {ok} unidad(es): {nombres}")
            else:
                mensaje(self.ventana,
                        "No se pudo expulsar (¿algún proceso la usa?). "
                        "Cierra las ventanas del gestor de archivos que "
                        "apunten a esa unidad e inténtalo de nuevo.",
                        Gtk.MessageType.WARNING)
            self.cargar()
        confirmar(self.ventana,
                  f"¿Expulsar {len(extraibles)} unidad(es) ({nombres})?\n"
                  "Se desmontarán primero todas sus particiones.",
                  lambda: en_hilo(hazlo, luego, self.ventana))


class PanelRed(PanelBase):
    """Hosts y DNS al estilo Stacer: /etc/hosts y /etc/resolv.conf.

    Los editores son EN LÍNEA (mismo remedio de foco): ninguna ventana
    flotante con campos de texto. Escribir no requiere permisos;
    pkexec solo entra al guardar."""

    def __init__(self, ventana):
        super().__init__("Red: hosts y DNS",
                         "Muestra y gestiona /etc/hosts y los servidores "
                         "DNS (/etc/resolv.conf).")
        self.ventana = ventana
        self.entradas: list = []
        self._edit = None

        # datos en columnas (como el resto de paneles) + selección múltiple
        cols = ["Estado", "IP", "Nombres", "Comentario"]
        self.modelo = Gtk.ListStore(str, str, str, str, object)
        self.vista = Gtk.TreeView(model=self.modelo)
        self.vista.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for i, titulo in enumerate(cols):
            r = Gtk.CellRendererText()
            # «Estado» con color (markup Pango) como en Servicios
            if i == 0:
                col = Gtk.TreeViewColumn(titulo, r, markup=i)
            else:
                col = Gtk.TreeViewColumn(titulo, r, text=i)
            col.set_expand(i in (2, 3))
            self.vista.append_column(col)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_child(self.vista)
        self.append(scroll)

        self.botones = [
            fila_boton("Añadir…", self.anadir),
            fila_boton("Editar…", self.editar),
            fila_boton("Eliminar…", self.eliminar),
            fila_boton("Activar", lambda *_: self.cambiar(True)),
            fila_boton("Desactivar", lambda *_: self.cambiar(False)),
            fila_boton("Actualizar lista", self.cargar, ppal=True),
        ]
        for b in self.botones:
            self.barra.append(b)

        # ---- editor EN LÍNEA de entradas de hosts ----
        self.campos_edit: dict[str, Gtk.Entry] = {}
        self.frm_edit = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.frm_edit.set_margin_top(10)
        # igual que en Repositorios: se oculta el MARCO, no la caja
        # (un Frame visible pinta el borde aunque su hijo no se vea)
        self.frm_edit.append(etiqueta("Entrada de /etc/hosts", "titulo"))
        self.lbl_edit_info = etiqueta("/etc/hosts", "subtitulo")
        self.frm_edit.append(self.lbl_edit_info)
        rejilla = Gtk.Grid(column_spacing=10, row_spacing=8)
        for i, nombre in enumerate(("Dirección IP", "Nombres",
                                    "Comentario (opcional)")):
            rejilla.attach(etiqueta(nombre, "subtitulo"), 0, i, 1, 1)
            e = Gtk.Entry(hexpand=True)
            self.campos_edit[nombre] = e
            rejilla.attach(e, 1, i, 1, 1)
        self.frm_edit.append(rejilla)
        fila_edit = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        fila_edit.append(fila_boton("Descartar cambios", self._ocultar_editor))
        fila_edit.append(fila_boton("Guardar cambios", self._guardar_editor,
                                    ppal=True))
        self.frm_edit.append(fila_edit)
        self.marco_edit = Gtk.Frame()
        self.marco_edit.add_css_class("editor")
        self.marco_edit.set_child(self.frm_edit)
        self.marco_edit.set_visible(False)   # oculto hasta que se pida
        self.append(self.marco_edit)

        # ---- servidores DNS ----
        self.lbl_dns = etiqueta("", "subtitulo")
        self.e_dns = Gtk.Entry(hexpand=True,
                               placeholder_text="p. ej. 1.1.1.1 8.8.8.8")
        fila_dns = Gtk.Box(spacing=8)
        fila_dns.append(self.e_dns)
        fila_dns.append(fila_boton("Guardar DNS", self._guardar_dns, ppal=True))
        cajon_dns = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        cajon_dns.set_margin_top(10)
        cajon_dns.set_margin_bottom(10)
        cajon_dns.set_margin_start(10)
        cajon_dns.set_margin_end(10)
        cajon_dns.append(etiqueta("Servidores DNS", "titulo"))
        cajon_dns.append(self.lbl_dns)
        cajon_dns.append(fila_dns)
        marco_dns = Gtk.Frame()
        marco_dns.set_child(cajon_dns)
        self.append(marco_dns)

        self.cargar()

    def cargar(self, *_, **__):
        def hazlo():
            self.entradas = redes.get_hosts()
            return redes.get_dns(), redes.resolv_gestionado()
        def luego(res):
            self.modelo.clear()
            for e in self.entradas:
                # mismo código de colores que Servicios: verde activa,
                # rojo inactiva (la celda usa markup Pango)
                estado = ("<b><span foreground='#16a34a'>✔ Activa"
                          "</span></b>" if e.activa else
                          "<span foreground='#dc2626'>✖ Inactiva</span>")
                self.modelo.append([
                    estado,
                    e.ip, " ".join(e.nombres), e.comentario or "", e])
            dns, gestion = res
            self.lbl_dns.set_text(
                " / ".join(dns) if dns else
                "Sin servidores DNS en /etc/resolv.conf")
            if gestion:
                self.lbl_dns.set_text(
                    self.lbl_dns.get_text() +
                    f"\n⚠ /etc/resolv.conf es un enlace a {gestion} "
                    "(systemd-resolved).")
            if not self.e_dns.get_text():
                self.e_dns.set_text(" ".join(dns))
        en_hilo_ligero(hazlo, luego, bloquear=None)

    def _seleccionados(self):
        return seleccionados_vista(self.vista, 4, self.ventana,
                                   "Selecciona antes una o más entradas "
                                   "de la tabla.")

    def _seleccionado(self):
        ee = self._seleccionados()
        return ee[0] if ee else None

    def anadir(self, *_):
        self._edit = None
        self.lbl_edit_info.set_text(
            "Nueva entrada (se añade al final de /etc/hosts)")
        for e in self.campos_edit.values():
            e.set_text("")
        self.marco_edit.set_visible(True)
        enfocar(self.campos_edit["Dirección IP"], self.ventana)

    def editar(self, *_):
        e = self._seleccionado()
        if e is None:
            return
        self._edit = e
        self.lbl_edit_info.set_text(
            f"Editando la entrada de la línea {e.linea + 1} de /etc/hosts")
        self.campos_edit["Dirección IP"].set_text(e.ip)
        self.campos_edit["Nombres"].set_text(" ".join(e.nombres))
        self.campos_edit["Comentario (opcional)"].set_text(e.comentario or "")
        self.marco_edit.set_visible(True)
        enfocar(self.campos_edit["Dirección IP"], self.ventana)

    def _ocultar_editor(self, *_):
        self._edit = None
        self.marco_edit.set_visible(False)

    def _guardar_editor(self, *_):
        ip = self.campos_edit["Dirección IP"].get_text().strip()
        nombres = self.campos_edit["Nombres"].get_text().split()
        nota = self.campos_edit["Comentario (opcional)"].get_text().strip()
        if not redes.ip_valida(ip):
            mensaje(self.ventana,
                    f"«{ip}» no es una dirección IP válida (IPv4 o IPv6).",
                    Gtk.MessageType.WARNING)
            return
        if not nombres:
            mensaje(self.ventana, "Escribe al menos un nombre de host.")
            return
        e = self._edit
        def hazlo():
            if e is None:
                redes.add_host(ip, nombres, nota or None)
            else:
                redes.edit_host(e, ip, nombres, nota or None)
            return True
        def luego(_ok):
            self.ventana.toast("Entrada de /etc/hosts guardada.")
            self._ocultar_editor()
            self.cargar()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def cambiar(self, activo):
        """Activa/comenta TODAS las entradas marcadas (Mayús+clic para
        rangos). Contraseña solo una vez por sesión (auth_admin_keep)."""
        entradas = self._seleccionados()
        if not entradas:
            return
        verbo = "Activar" if activo else "Desactivar"
        def hazlo():
            for e in entradas:
                redes.set_host_status(e, activo)
            return True
        def luego(_ok):
            self.ventana.toast(f"{verbo}das: {len(entradas)} entradas.")
            self.cargar()
        confirmar(self.ventana,
                  f"¿{verbo.lower()} las {len(entradas)} entrada(s) "
                  "seleccionado(s) de /etc/hosts?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def eliminar(self, *_):
        """Elimina TODAS las entradas marcadas, con confirmación."""
        entradas = self._seleccionados()
        if not entradas:
            return
        def hazlo():
            for e in entradas:
                redes.remove_host(e)
            return True
        def luego(_ok):
            self.ventana.toast(f"Eliminadas: {len(entradas)} entradas.")
            self.cargar()
        confirmar(self.ventana,
                  f"¿Eliminar de /etc/hosts las {len(entradas)} "
                  "entrada(s) seleccionado(s)?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def _guardar_dns(self, *_):
        servidores = self.e_dns.get_text().split()
        if not servidores:
            mensaje(self.ventana,
                    "Escribe al menos una IP de servidor DNS.")
            return
        gestion = redes.resolv_gestionado()
        def hazlo():
            return redes.set_dns(servidores, forzar=True)
        def luego(res):
            ok, err = res
            if not ok:
                mensaje(self.ventana, err, Gtk.MessageType.WARNING)
                return
            self.ventana.toast("Servidores DNS actualizados. "
                               "Prueba con: resolvectl status")
            self.cargar()
        def aplicar():
            en_hilo_ligero(hazlo, luego, bloquear=self.botones)
        if gestion:
            confirmar(self.ventana,
                      f"⚠ /etc/resolv.conf es un enlace a {gestion}:\n"
                      "lo gestiona systemd-resolved. Si lo sustituyes,\n"
                      "dejará de aplicar la configuración automática.\n\n"
                      "¿Continuar igualmente?",
                      aplicar)
        else:
            aplicar()


class PanelPaquetes(PanelBase):
    """Tres modos bien separados: «Instalar» (con TRES orígenes:
    repositorios apt, tienda Snap y ficheros AppImage propios),
    «Desinstalar» (lo que ya tienes: paquetes del gestor dpkg/apt,
    snaps y AppImages) y «Actualizar» (los paquetes con versión más
    nueva esperando en los repositorios). Las barras de botones de
    cada modo van dentro de un marco, separadas de los resultados."""

    PESTANAS = [   # sub-pestañas de la pestaña «Desinstalar»
        ("apt", "Debian (apt)", "Paquetes instalados con el gestor (dpkg o equivalente)."),
        ("snap", "Snap", "Paquetes snap («snap list»). Necesita el demonio snapd."),
        ("appimage", "AppImage", "Ficheros .AppImage en ~/Applications, ~/.local/bin, "
         "~/Descargas, /opt y otras ubicaciones típicas."),
    ]

    def __init__(self, ventana):
        super().__init__("Paquetes",
                         "Instalar y desinstalar, cada cosa en su pestaña. "
                         "Se eleva con pkexec cuando hace falta.")
        self.ventana = ventana
        self._cargando = False
        self.datos: dict[str, list[str]] = {"apt": [], "snap": [], "appimage": []}
        self.resultados: dict[str, list[tuple[str, str, bool]]] = {
            "apt": [], "snap": []}
        self.elegidos_app: list[str] = []
        # paquetes con versión nueva disponible (pestaña «Actualizar»)
        self.mejorables: list[tuple[str, str, str]] = []

        # dos MODOS claramente separados: instalar y desinstalar
        self.pila_modo = Gtk.Stack(hexpand=True, vexpand=True,
                                  transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.selector_modo = Gtk.StackSwitcher(halign=Gtk.Align.CENTER)
        self.selector_modo.set_stack(self.pila_modo)

        # ---------- pestaña INSTALAR: TRES orígenes ------------------
        # Cada origen tiene su página propia (apt, snap o AppImage)
        # con su buscador y su lista; el botón «Instalar marcados…»
        # actúa sobre el origen VISIBLE.
        inst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # encabezado del modo INSTALAR, con fondo de COLOR que lo
        # separa de los resultados de abajo: título, subtítulo y el
        # selector de origen, todos dentro de la «cabecera-modo»
        cab_inst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        cab_inst.set_css_classes(["cabecera-modo"])
        cab_inst.append(etiqueta("Instalar software nuevo", "titulo"))
        cab_inst.append(etiqueta(
            "Elige el origen abajo (Repositorios apt, tienda Snap o "
            "ficheros AppImage), busca o elige, marca y pulsa "
            "«Instalar marcados…», que actúa sobre el origen visible.",
            "subtitulo"))
        self.pila_inst = Gtk.Stack(
            hexpand=True, vexpand=True,
            transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.selector_inst = Gtk.StackSwitcher(halign=Gtk.Align.CENTER)
        self.selector_inst.set_stack(self.pila_inst)
        cab_inst.append(self.selector_inst)
        inst.append(cab_inst)
        self.listas: dict[str, Gtk.ListBox] = {}

        # ----- origen apt: buscar en los repositorios configurados --
        pag_apt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.filtro_repo = Gtk.SearchEntry(
            hexpand=True,
            placeholder_text="Buscar en los repositorios (p. ej. gimp)…")
        self.filtro_repo.connect("activate", self.buscar)
        self.btn_buscar = fila_boton("Buscar en repositorios",
                                     self.buscar, ppal=True)
        fila_buscar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        fila_buscar.append(self.filtro_repo)
        fila_buscar.append(self.btn_buscar)
        pag_apt.append(fila_buscar)
        self.lbl_resultados = etiqueta(
            "Escribe qué buscar y pulsa Intro; los resultados aparecen "
            "abajo, para marcar e instalar.", "subtitulo")
        pag_apt.append(self.lbl_resultados)
        lb_buscar = Gtk.ListBox(hexpand=True, vexpand=True,
                                selection_mode=Gtk.SelectionMode.MULTIPLE,
                                show_separators=True)
        lb_buscar.set_margin_top(6); lb_buscar.set_margin_bottom(6)
        lb_buscar.set_margin_start(6); lb_buscar.set_margin_end(6)
        scroll_i = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll_i.set_child(lb_buscar)
        self.listas["buscar"] = lb_buscar
        self._clics_habituales(lb_buscar)
        pag_apt.append(scroll_i)
        self.pila_inst.add_titled(pag_apt, "apt", "Repositorios (apt)")

        # ----- origen snap: buscar en la tienda de snaps ------------
        pag_snap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.filtro_snap = Gtk.SearchEntry(
            hexpand=True,
            placeholder_text="Buscar en la tienda Snap (p. ej. vlc)…")
        self.filtro_snap.connect("activate", self.buscar)
        self.btn_buscar_snap = fila_boton("Buscar en la tienda Snap",
                                         self.buscar, ppal=True)
        fila_buscar_snap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                   spacing=8)
        fila_buscar_snap.append(self.filtro_snap)
        fila_buscar_snap.append(self.btn_buscar_snap)
        pag_snap.append(fila_buscar_snap)
        self.lbl_resultados_snap = etiqueta(
            "Escribe qué buscar y pulsa Intro; los resultados aparecen "
            "abajo, para marcar e instalar.", "subtitulo")
        pag_snap.append(self.lbl_resultados_snap)
        lb_snap = Gtk.ListBox(hexpand=True, vexpand=True,
                              selection_mode=Gtk.SelectionMode.MULTIPLE,
                              show_separators=True)
        lb_snap.set_margin_top(6); lb_snap.set_margin_bottom(6)
        lb_snap.set_margin_start(6); lb_snap.set_margin_end(6)
        scroll_snap = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll_snap.set_child(lb_snap)
        self.listas["buscar_snap"] = lb_snap
        self._clics_habituales(lb_snap)
        pag_snap.append(scroll_snap)
        self.pila_inst.add_titled(pag_snap, "snap", "Snap")

        # ----- origen AppImage: elegir ficheros y copiarlos ---------
        pag_app = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        pag_app.append(etiqueta(
            "Elige ficheros .AppImage de tu disco (p. ej. de "
            "«Descargas»): se copian a ~/Applications, quedan con "
            "permisos de ejecución y aparecen en el menú de "
            "aplicaciones. No necesita permisos de administrador.",
            "subtitulo"))
        self.btn_elegir = fila_boton("Elegir AppImage(s)…",
                                     self.elegir_appimage, ppal=True)
        pag_app.append(self.btn_elegir)
        lb_app = Gtk.ListBox(hexpand=True, vexpand=True,
                             selection_mode=Gtk.SelectionMode.MULTIPLE,
                             show_separators=True)
        lb_app.set_margin_top(6); lb_app.set_margin_bottom(6)
        lb_app.set_margin_start(6); lb_app.set_margin_end(6)
        scroll_app = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll_app.set_child(lb_app)
        self.listas["elegir_app"] = lb_app
        self._clics_habituales(lb_app)
        pag_app.append(scroll_app)
        self.lbl_resultados_app = etiqueta(
            "Sin AppImage elegido todavía.", "subtitulo")
        pag_app.append(self.lbl_resultados_app)
        self.pila_inst.add_titled(pag_app, "appimage", "AppImage")

        inst.append(self.pila_inst)
        # el mismo botón instala lo marcado del origen VISIBLE
        self.btn_instalar = fila_boton("Instalar marcados…", self.instalar)
        self.btn_actualizar = fila_boton("Actualizar listas", self.actualizar)
        fila_inst = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                            halign=Gtk.Align.END)
        fila_inst.append(self.btn_instalar)
        fila_inst.append(self.btn_actualizar)
        # los botones de acción van dentro de un MARCO, separados de
        # los resultados de arriba (petición de Esteban: así se ve de
        # un vistazo qué ordena cada botón y dónde están las listas)
        fila_inst.set_margin_top(8)
        fila_inst.set_margin_bottom(8)
        fila_inst.set_margin_start(8)
        fila_inst.set_margin_end(8)
        marco_inst = Gtk.Frame()
        marco_inst.set_child(fila_inst)
        marco_inst.set_margin_top(6)
        inst.append(marco_inst)
        self.pila_modo.add_titled(inst, "instalar", "Instalar")

        # ---------- pestaña DESINSTALAR: lo que ya está instalado ----
        des = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # encabezado del modo DESINSTALAR con fondo de COLOR, como el
        # de «Instalar»: título, subtítulo, filtro y resumen arriba;
        # la lista de instalados queda claramente debajo
        cab_des = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        cab_des.set_css_classes(["cabecera-modo"])
        cab_des.append(etiqueta("Desinstalar software", "titulo"))
        cab_des.append(etiqueta(
            "Lo que ya tienes instalado, por origen (apt, Snap, "
            "AppImage): filtra, marca y pulsa "
            "«Desinstalar seleccionado…».",
            "subtitulo"))
        self.filtro = Gtk.SearchEntry(hexpand=True,
                                      placeholder_text="Filtrar los instalados…")
        self.filtro.connect("search-changed", lambda *_: self.rellenar())
        cab_des.append(self.filtro)
        self.lbl_resumen = etiqueta("…", "resumen")
        cab_des.append(self.lbl_resumen)
        des.append(cab_des)
        self.pila = Gtk.Stack(hexpand=True, vexpand=True,
                              transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.selector = Gtk.StackSwitcher(halign=Gtk.Align.CENTER)
        self.selector.set_stack(self.pila)
        des.append(self.selector)
        for clave, titulo, _desc in self.PESTANAS:
            lb = Gtk.ListBox(hexpand=True, vexpand=True,
                             selection_mode=Gtk.SelectionMode.MULTIPLE,
                             show_separators=True)
            lb.set_margin_top(6); lb.set_margin_bottom(6)
            lb.set_margin_start(6);  lb.set_margin_end(6)
            scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
            scroll.set_child(lb)
            self.pila.add_titled(scroll, clave, titulo)
            self.listas[clave] = lb
            self._clics_habituales(lb)
        des.append(self.pila)
        self.btn_desinstalar = fila_boton("Desinstalar seleccionado…",
                                          self.desinstalar, ppal=True)
        # mismo MARCO para el botón de «Desinstalar», separado de la
        # lista de instalados (igual que en «Instalar»)
        fila_des = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                           halign=Gtk.Align.END)
        fila_des.append(self.btn_desinstalar)
        fila_des.set_margin_top(8)
        fila_des.set_margin_bottom(8)
        fila_des.set_margin_start(8)
        fila_des.set_margin_end(8)
        marco_des = Gtk.Frame()
        marco_des.set_child(fila_des)
        marco_des.set_margin_top(6)
        des.append(marco_des)
        self.pila_modo.add_titled(des, "desinstalar", "Desinstalar")

        # ---------- pestaña ACTUALIZAR: mejoras pendientes (Esteban) --
        act = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # encabezado con fondo de COLOR, como los otros dos modos
        cab_act = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        cab_act.set_css_classes(["cabecera-modo"])
        cab_act.append(etiqueta("Actualizar software", "titulo"))
        self.lbl_num_mejorables = etiqueta(
            "Pulsa «Actualizar listas» para leer la lista de "
            "actualizables.", "resumen")
        cab_act.append(self.lbl_num_mejorables)
        act.append(cab_act)
        lb_mejorables = Gtk.ListBox(hexpand=True, vexpand=True,
                                    selection_mode=Gtk.SelectionMode.NONE,
                                    show_separators=True)
        lb_mejorables.set_margin_top(6)
        lb_mejorables.set_margin_bottom(6)
        lb_mejorables.set_margin_start(6)
        lb_mejorables.set_margin_end(6)
        scroll_m = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll_m.set_child(lb_mejorables)
        self.listas["mejorables"] = lb_mejorables
        act.append(scroll_m)
        self.btn_listas_act = fila_boton(
            "Actualizar listas", self.actualizar)
        self.btn_mejorar = fila_boton("Actualizar paquetes", self.mejorar,
                                      ppal=True)
        fila_act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                           halign=Gtk.Align.END)
        fila_act.append(self.btn_listas_act)
        fila_act.append(self.btn_mejorar)
        fila_act.set_margin_top(8)
        fila_act.set_margin_bottom(8)
        fila_act.set_margin_start(8)
        fila_act.set_margin_end(8)
        marco_act = Gtk.Frame()
        marco_act.set_child(fila_act)
        marco_act.set_margin_top(6)
        act.append(marco_act)
        self.pila_modo.add_titled(act, "actualizar", "Actualizar")

        self.append(self.selector_modo)
        self.append(self.pila_modo)

        # estado de «Actualizar listas»: cuenta en directo qué está
        # haciendo, en la etiqueta ámbar bajo la barra (igual que el
        # análisis de repositorios), visible en ambas pestañas
        self.lbl_estado = Gtk.Label(halign=Gtk.Align.START, hexpand=True,
                                    xalign=0,
                                    ellipsize=Pango.EllipsizeMode.END)
        self.lbl_estado.set_css_classes(["analisis"])
        self.lbl_estado.set_margin_top(6)
        self.lbl_estado.set_text(
            "Las listas se refrescan al abrir y tras cada operación.")
        self.insert_child_after(self.lbl_estado, self.barra)

        self.botones = [self.btn_buscar, self.btn_buscar_snap,
                        self.btn_elegir, self.btn_instalar,
                        self.btn_desinstalar, self.btn_actualizar,
                        self.btn_listas_act,
                        self.btn_mejorar]
        self.cargar()

    # ------------------------------------------------------ selección con clic

    def _clics_habituales(self, lb: Gtk.ListBox):
        """Marcar y DESMARCAR con un clic ordinario: el ListBox de
        GTK 4 en modo MULTIPLE es incapaz de desmarcar con clic
        (fallo conocido nº 552 de GTK: el clic nunca suelta una
        fila). Capturamos el clic con un GestureClick en fase de
        captura y reclamamos la secuencia, de modo que el manejo
        por defecto no interfiera: clic marca/desmarca sin borrar
        las demás marcas, Ctrl+clic alterna y Mayús+clic marca el
        rango desde la última fila clicada. Las filas de aviso
        (sin nombre) se ignoran."""
        ancla: dict = {"fila": None}
        gesto = Gtk.GestureClick()
        gesto.set_button(1)
        gesto.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        lb.add_controller(gesto)

        def presionado(g, _n, _x, y):
            fila = lb.get_row_at_y(y)
            if fila is None or not fila.get_name():
                return                    # aviso, no marcable
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            estado = g.get_current_event_state()
            if estado & Gdk.ModifierType.SHIFT_MASK and ancla["fila"] is not None:
                filas = []
                h = lb.get_first_child()
                while h is not None:
                    filas.append(h)
                    h = h.get_next_sibling()
                try:
                    a, b = sorted((filas.index(fila),
                                   filas.index(ancla["fila"])))
                except ValueError:        # el ancla ya no existe
                    ancla["fila"] = None
                    if fila.is_selected():
                        lb.unselect_row(fila)
                    else:
                        lb.select_row(fila)
                    return
                lb.unselect_all()
                for f in filas[a:b + 1]:
                    if f.get_name():
                        lb.select_row(f)
                return
            ancla["fila"] = fila
            if fila.is_selected():
                lb.unselect_row(fila)
            else:
                lb.select_row(fila)

        gesto.connect("pressed", presionado)

    # ------------------------------------------------------------ carga

    def actualizar(self, *_):
        """«Actualizar listas»: ejecuta 'apt-get update' con permisos
        de administrador, por la pasarela polkit (igual que el botón
        del panel de Repositorios), pintando en vivo cada línea de
        apt —Obj:, Des:, Err:…— en la etiqueta ámbar. Al terminar
        muestra los avisos de apt (líneas W:, E: y N:
        de claves débiles,
        repositorios que fallan…) y corrige SOLO los de arquitectura
        (ver saneo_arquitecturas); después relee las listas de
        paquetes instalados, cuyos pasos también se cuentan."""
        self.lbl_estado.set_text("Ejecutando 'apt-get update'…")
        avisos: list[str] = []
        def progreso(linea):
            linea = linea.strip()
            if linea:
                GLib.idle_add(self.lbl_estado.set_text, linea)
        def hazlo():
            return repositorios.apt_update(progreso, avisos)
        def luego(ok):
            if not ok:
                self.lbl_estado.set_text(
                    "✖ 'apt-get update' falló (ejecútalo en un "
                    "terminal para ver el error).")
                self.ventana.toast(
                    "✖ No se pudo actualizar la lista de paquetes.")
                if avisos:
                    mostrar_avisos_update(self.ventana, avisos)
                return
            self.lbl_estado.set_text(
                "✔ apt-get update terminado; releyendo lo instalado…")
            self.ventana.toast("✔ Lista de paquetes actualizada.")
            mostrar_avisos_update(self.ventana, avisos)
            saneo_arquitecturas(self.ventana, avisos,
                                bloquear=self.botones)
            self.cargar()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def cargar(self, *_, **__):
        if self._cargando:
            return
        self._cargando = True
        self.lbl_estado.set_text("Actualizando las listas de paquetes…")
        def paso(texto):      # desde el hilo de trabajo: al bucle de GTK
            GLib.idle_add(self.lbl_estado.set_text, texto)
        def hazlo():
            paso("Leyendo los paquetes del sistema (dpkg)…")
            apt = desinstalador.get_packages()
            paso("Leyendo los paquetes snap…")
            snap = desinstalador.get_snap_packages()
            paso("Buscando ficheros AppImage…")
            appimage = desinstalador.get_appimages()
            self.datos = {"apt": apt, "snap": snap, "appimage": appimage}
            return True
        def luego(_ok):
            self._cargando = False
            self.rellenar()
            self.lbl_estado.set_text(
                f"✔ Listas actualizadas — Debian: {len(self.datos['apt'])}"
                f"  ·  Snap: {len(self.datos['snap'])}  ·  "
                f"AppImage: {len(self.datos['appimage'])}")
            # de paso, la pestaña «Actualizar» relee los mejorables
            # (sin permisos); su resultado pisa el mensaje de arriba
            self.buscar_mejorables()
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    # ---------------------------------------- pestaña «Actualizar» (1.25)

    def buscar_mejorables(self, *_):
        """Relee 'apt list --upgradable' (sin permisos) y repinta la
        lista de la pestaña «Actualizar» con tripletas
        (paquete, versión nueva, versión instalada)."""
        def hazlo():
            return desinstalador.get_upgradable()

        def luego(trios):
            self.mejorables = trios or []
            self.rellenar_mejorables()
            if self.mejorables:
                self.lbl_estado.set_text(
                    f"✔ {len(self.mejorables)} paquete(s) con "
                    "actualización disponible (pestaña «Actualizar»).")
            else:
                self.lbl_estado.set_text(
                    "✔ Ningún paquete instalado tiene versión más "
                    "nueva; todo el software está al día.")
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def rellenar_mejorables(self):
        """Pinta la lista de la pestaña «Actualizar»: informativa,
        sin marcaje (las tripletas vienen de get_upgradable)."""
        lb = self.listas["mejorables"]
        while True:
            hijo = lb.get_first_child()
            if hijo is None:
                break
            lb.remove(hijo)
        self.lbl_num_mejorables.set_text(
            f"{len(self.mejorables)} paquete(s) actualizable(s)"
            if self.mejorables else
            "Sin mejoras pendientes: todo al día (o pulsa «Actualizar "
            "listas» antes).")
        if not self.mejorables:
            lb.append(etiqueta(
                "Aquí aparecerán los paquetes con versión más nueva "
                "en los repositorios.", "subtitulo"))
            return
        for nombre, nueva, vieja in self.mejorables:
            fila = Gtk.ListBoxRow()
            f2 = etiqueta(f"{nombre} — {vieja} → {nueva}")
            f2.set_margin_top(4)
            f2.set_margin_bottom(4)
            f2.set_margin_start(8)
            f2.set_margin_end(8)
            fila.set_child(f2)
            lb.append(fila)

    def mejorar(self, *_):
        """«Actualizar paquetes»: ejecuta 'apt-get --yes upgrade' por la
        pasarela polkit (UNA sola elevación), con el avance de apt en
        vivo en la etiqueta ámbar, como el análisis de repositorios.
        Pide confirmación: a diferencia del saneo Signed-By, esto
        instala versiones nuevas en el sistema."""
        if not self.mejorables:
            mensaje(self.ventana,
                    "No hay paquetes actualizables en la lista: pulsa "
                    "«Actualizar listas» primero.")
            return
        muestra = ", ".join(p for p, _n, _a in self.mejorables[:8])
        if len(self.mejorables) > 8:
            muestra += f" y {len(self.mejorables) - 8} más"

        def progreso(linea):
            linea = linea.strip()
            if linea:
                GLib.idle_add(self.lbl_estado.set_text, linea)

        def hazlo():
            return desinstalador.upgrade_packages(progreso)

        def luego(ok):
            if ok:
                self.ventana.toast("✔ Paquetes actualizados.")
            else:
                mensaje(self.ventana,
                        "'apt-get upgrade' falló (mira la etiqueta de "
                        "arriba o ejecútalo en un terminal para ver "
                        "el error).", Gtk.MessageType.WARNING)
            self.buscar_mejorables()

        confirmar(self.ventana,
                  f"¿Actualizar {len(self.mejorables)} paquete(s) "
                  f"({muestra}) con 'apt-get upgrade'?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def rellenar(self):
        texto = self.filtro.get_text().strip().lower()
        totales = {}
        for clave, _titulo, desc in self.PESTANAS:
            lb = self.listas[clave]
            while True:               # vaciar la ListBox fila a fila
                hijo = lb.get_first_child()
                if hijo is None:
                    break
                lb.remove(hijo)
            visibles = [p for p in self.datos.get(clave, [])
                        if not texto or texto in p.lower()]
            totales[clave] = len(visibles)
            if not visibles:
                lb.append(etiqueta(desc, "subtitulo"))  # aviso, no seleccionable
                continue
            for nombre in visibles:
                fila = Gtk.ListBoxRow()
                fila.set_name(nombre)      # marca de fila marcable
                etiqueta_f = etiqueta(nombre)
                etiqueta_f.set_margin_top(4); etiqueta_f.set_margin_bottom(4)
                etiqueta_f.set_margin_start(8);  etiqueta_f.set_margin_end(8)
                fila.set_child(etiqueta_f)
                lb.append(fila)
        self.lbl_resumen.set_text(
            f"Debian: {totales['apt']}  ·  Snap: {totales['snap']}  ·  "
            f"AppImage: {totales['appimage']}"
            + ("   (filtrado)" if texto else ""))

        # pestaña «Instalar»: resultados del origen apt y del snap; el
        # propio texto de búsqueda filtra los de la última búsqueda
        for origen, entrada, clave, lbl in (
                ("apt", self.filtro_repo, "buscar", self.lbl_resultados),
                ("snap", self.filtro_snap, "buscar_snap",
                 self.lbl_resultados_snap)):
            lb = self.listas[clave]
            while True:
                hijo = lb.get_first_child()
                if hijo is None:
                    break
                lb.remove(hijo)
            filtro = entrada.get_text().strip().lower()
            pares = [r for r in self.resultados.get(origen, [])
                     if not filtro or filtro in r[0].lower()
                     or filtro in r[1].lower()]
            if not pares:
                lb.append(etiqueta(
                    "Sin resultados aún: busca arriba lo que quieras "
                    "instalar.", "subtitulo"))
            else:
                for nombre, descrip, ya in pares:
                    fila = Gtk.ListBoxRow()
                    caja = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                   spacing=8)
                    etiqueta_f = etiqueta(f"{nombre} — {descrip}")
                    etiqueta_f.set_hexpand(True)
                    caja.append(etiqueta_f)
                    if ya:
                        marca = etiqueta("✔ ya instalado", "estado-ok")
                        caja.append(marca)
                    etiqueta_f.set_margin_top(4)
                    etiqueta_f.set_margin_bottom(4)
                    etiqueta_f.set_margin_start(8)
                    etiqueta_f.set_margin_end(8)
                    fila.set_child(caja)
                    fila.set_name(nombre)      # nombre real del paquete
                    lb.append(fila)
            lbl.set_text(
                f"{len(pares)} paquete(s) listados — marca con "
                "Mayús/Ctrl+clic y pulsa «Instalar marcados…»."
                if pares else
                "Escribe qué buscar y pulsa Intro; los resultados "
                "aparecen abajo, para marcar e instalar.")

        # origen AppImage: los ficheros elegidos en el selector -----
        lb = self.listas["elegir_app"]
        while True:
            hijo = lb.get_first_child()
            if hijo is None:
                break
            lb.remove(hijo)
        if not self.elegidos_app:
            lb.append(etiqueta(
                "Pulsa «Elegir AppImage(s)…» para seleccionar ficheros "
                "del disco.", "subtitulo"))
        else:
            for ruta in self.elegidos_app:
                fila = Gtk.ListBoxRow()
                etiqueta_f = etiqueta(Path(ruta).name)
                etiqueta_f.set_margin_top(4); etiqueta_f.set_margin_bottom(4)
                etiqueta_f.set_margin_start(8);  etiqueta_f.set_margin_end(8)
                fila.set_child(etiqueta_f)
                fila.set_name(ruta)             # ruta completa
                lb.append(fila)
        self.lbl_resultados_app.set_text(
            f"{len(self.elegidos_app)} AppImage(s) elegidos — marca "
            "con Mayús/Ctrl+clic y pulsa «Instalar marcados…»."
            if self.elegidos_app else
            "Pulsa «Elegir AppImage(s)…» para seleccionar ficheros.")

    # ------------------------------------------------------------ acciones

    def desinstalar(self, *_):
        """Desinstala TODOS los elementos marcados de la sub-pestaña
        activa de «Desinstalar» (Mayús+clic para rangos). apt y snap
        agrupan las peticiones en UNA sola elevación; los AppImage se
        borran uno a uno."""
        clave = self.pila.get_visible_child_name()
        filas = self.listas[clave].get_selected_rows()
        if not filas or not self.datos.get(clave):
            mensaje(self.ventana,
                    "Selecciona antes uno o más elementos de la lista.")
            return
        objetos = [f.get_name() for f in filas]
        if clave in ("apt", "snap"):
            nombres = objetos
        else:
            nombres = [o.strip() for o in objetos]
        verbo = {"apt": "paquete del sistema", "snap": "paquete snap",
                 "appimage": "fichero AppImage"}[clave]

        def hazlo():
            if clave == "snap":
                return desinstalador.uninstall_snap_packages(nombres)
            if clave == "appimage":
                return sum(bool(desinstalador.remove_appimage(n))
                           for n in nombres)
            return desinstalador.uninstall_packages(nombres)

        def luego(ok):
            if ok:
                self.ventana.toast(
                    f"Desinstalados: {', '.join(nombres)}")
            else:
                mensaje(self.ventana,
                        f"No se pudieron desinstalar: {', '.join(nombres)} "
                        "(¿permisos?).",
                        Gtk.MessageType.WARNING)
            self.cargar()

        confirmar(self.ventana,
                  f"¿Desinstalar {len(nombres)} elemento(s) ({verbo})?",
                  lambda: en_hilo_ligero(hazlo, luego,
                                         bloquear=self.botones))

    def buscar(self, *_):
        """Busca en el origen VISIBLE de la pestaña «Instalar»:
        «apt-cache search» para los repositorios apt o «snap find»
        para la tienda Snap (ambos sin permisos), y pinta los
        resultados. En hilo: recorrer los índices de apt puede tardar
        un poco la primera vez."""
        origen = self.pila_inst.get_visible_child_name()
        if origen == "snap" and not desinstalador.which("snap"):
            mensaje(self.ventana,
                    "No hay snap en este sistema (¿falta snapd?). "
                    "Instálalo con: sudo apt install snapd")
            return
        entrada = self.filtro_snap if origen == "snap" else self.filtro_repo
        texto = entrada.get_text().strip()
        if not texto:
            mensaje(self.ventana,
                    "Escribe antes qué buscar (p. ej. «gimp»).")
            return
        if origen == "snap":
            def hazlo():
                return desinstalador.search_snaps(texto)
        else:
            def hazlo():
                return desinstalador.search_packages(texto)
        def luego(pares):
            self.resultados[origen] = pares or []
            self.rellenar()
            tienda = " la tienda Snap" if origen == "snap" else ""
            self.ventana.toast(
                f"{len(pares or [])} resultado(s) en{tienda} "
                f"para «{texto}».")
        en_hilo_ligero(hazlo, luego, bloquear=self.botones)

    def elegir_appimage(self, *_):
        """Selector de ficheros AppImage (puede ser múltiple) para el
        tercer origen de instalación: los elegidos se listan y se
        copian a ~/Applications al pulsar «Instalar marcados…».

        Usa Gtk.FileDialog (GTK 4.10+), el sustituto moderno de
        FileChooserNative: el nativo es el que provoca en algunos
        equipos X11 el «thaw_updates: assertion 'GTK_IS_FILE_SYSTEM_
        MODEL (model)' failed» terminado en violación de segmento
        (crash conocido de FileChooserNative en GTK 4). FileDialog
        no usa el widget de árbol nativo y no sufre ese fallo; si el
        GTK fuera viejo (< 4.10), se replega al selector antiguo.
        """
        from gi.repository import Gio
        def con_rutas(rutas):
            self.elegidos_app = rutas
            self.rellenar()
        if hasattr(Gtk, "FileDialog"):
            dlg = Gtk.FileDialog()
            dlg.set_title("Elige ficheros AppImage")
            filtro = Gtk.FileFilter()
            filtro.set_name("AppImage (*.AppImage)")
            filtro.add_pattern("*.AppImage")
            filtro.add_pattern("*.appimage")
            filtros = Gio.ListStore.new(Gtk.FileFilter.__gtype__)
            filtros.append(filtro)
            dlg.set_filters(filtros)
            def respuesta(d, tarea):
                try:
                    lista = d.open_multiple_finish(tarea)
                except GLib.Error:
                    return            # cancelado por el usuario
                rutas = [
                    lista.get_item(i).get_path()
                    for i in range(lista.get_n_items())
                ]
                if rutas:
                    con_rutas(rutas)
            dlg.open_multiple(self.ventana, None, respuesta)
            return
        # repliegue para GTK < 4.10 (el nativo clásico)
        dlg0 = Gtk.FileChooserNative.new(
            "Elige ficheros AppImage", self.ventana,
            Gtk.FileChooserAction.OPEN, None, None)
        dlg0.set_select_multiple(True)
        f2 = Gtk.FileFilter()
        f2.set_name("AppImage (*.AppImage)")
        f2.add_pattern("*.AppImage")
        f2.add_pattern("*.appimage")
        dlg0.add_filter(f2)
        def resp(d, r):
            if r == Gtk.ResponseType.ACCEPT:
                con_rutas([f.get_path() for f in d.get_files()])
        dlg0.connect("response", resp)
        dlg0.show()

    def instalar(self, *_):
        """Instala lo marcado del origen VISIBLE de «Instalar»:
        apt-get install -y (una elevación) para apt, snap install
        (una elevación) para la tienda Snap y copia + permisos + menú
        (SIN elevación) para los AppImage elegidos."""
        origen = self.pila_inst.get_visible_child_name()
        if origen == "appimage":
            filas = self.listas["elegir_app"].get_selected_rows()
            if not filas:
                mensaje(self.ventana,
                        "Pulsa «Elegir AppImage(s)…» y marca antes uno "
                        "o más ficheros de la lista.")
                return
            rutas = [f.get_name() for f in filas]
            def hazlo():
                return [desinstalador.install_appimage(r) for r in rutas]
            def luego(res):
                bien = [d for o, d in res if o]
                mal = [d for o, d in res if not o]
                if bien:
                    self.ventana.toast(
                        f"✔ {len(bien)} AppImage(s) en ~/Applications.")
                if mal:
                    mensaje(self.ventana,
                            "No se pudo instalar:\n  " + "\n  ".join(mal),
                            Gtk.MessageType.WARNING)
                self.elegidos_app = []
                self.rellenar()
                self.cargar()
            confirmar(self.ventana,
                      f"¿Instalar {len(rutas)} AppImage(s) en "
                      "~/Applications con su entrada de menú?",
                      lambda: en_hilo(hazlo, luego, self.ventana))
            return
        clave = "buscar_snap" if origen == "snap" else "buscar"
        filas = self.listas[clave].get_selected_rows()
        if not filas:
            mensaje(self.ventana,
                    "Busca y marca antes uno o más elementos de la "
                    "lista de resultados.")
            return
        nombres = [f.get_name() for f in filas]
        if origen == "snap":
            def hazlo():
                return desinstalador.install_snaps(nombres)
        else:
            def hazlo():
                return desinstalador.install_packages(nombres)
        def luego(ok):
            if ok:
                self.ventana.toast(f"✔ Instalados: {', '.join(nombres)}")
            else:
                mensaje(self.ventana,
                        f"No se pudo instalar: {', '.join(nombres)} "
                        "(¿existe?, ¿permisos?).",
                        Gtk.MessageType.WARNING)
            self.cargar()
        confirmar(self.ventana,
                  f"¿Instalar {len(nombres)} elemento(s): "
                  f"{', '.join(nombres)}?",
                  lambda: en_hilo(hazlo, luego, self.ventana))


class PanelAcerca(PanelBase):
    """La última herramienta del lateral izquierdo: lo que antes daba
    el botón «Acerca de» de la barra superior. Ahora es una página
    normal (sin AboutDialog, que en algunos escritorios no llegaba a
    verse): versión leída del changelog del paquete, autor y licencia."""

    def __init__(self, ventana):
        super().__init__("Acerca de",
                         "Versión, autor y licencia de Control Center.")
        self.set_valign(Gtk.Align.START)
        caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for texto, css in (
            ("Control Center", "titulo"),
            ("Versión instalada: " + version_instalada(), None),
            ("Optimizador de sistema en Python y GTK 4.", "subtitulo"),
            ("Autor: 2026 Esteban Manuel Navas Martín "
             "<algodelinux@gmail.com>", None),
            ("Licencia: GNU General Public License, versión 3", None),
        ):
            l = etiqueta(texto, css)
            l.set_halign(Gtk.Align.CENTER)
            caja.append(l)
        caja.set_margin_top(18)
        caja.set_margin_bottom(18)
        caja.set_margin_start(24)
        caja.set_margin_end(24)
        marco = Gtk.Frame()
        marco.set_child(caja)
        marco.set_margin_top(10)
        self.append(marco)


class PanelManual(PanelBase):
    """Manual de usuario EN LÍNEA: el MANUAL.md que incluye el paquete,
    leído de /usr/share/doc/control-center y mostrado dentro de la propia
    ventana (sin abrir archivos externos ni navegador). Lleva un
    buscador que salta de coincidencia en coincidencia."""

    RUTA = "/usr/share/doc/control-center/MANUAL.md"

    def __init__(self, ventana):
        super().__init__("Manual de usuario",
                         "El manual del paquete, en línea dentro de "
                         "Control Center: pulsa «Buscar» para ir saltando "
                         "de coincidencia en coincidencia.")
        self.ventana = ventana
        try:
            texto = Path(self.RUTA).read_text(encoding="utf-8")
        except OSError:
            texto = (f"No se encontró el manual en:\n{self.RUTA}\n\n"
                     "Reinstala el paquete para recuperarlo.")
        buf = Gtk.TextBuffer()
        self._render_manual(buf, texto)
        self.vista = Gtk.TextView(buffer=buf, editable=False,
                                  cursor_visible=False,
                                  wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                  hexpand=True, vexpand=True)
        self.vista.set_top_margin(14)
        self.vista.set_bottom_margin(14)
        self.vista.set_left_margin(12)
        self.vista.set_right_margin(12)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.vista)
        marco_doc = Gtk.Frame()
        marco_doc.set_child(scroll)
        marco_doc.set_vexpand(True)
        self.append(marco_doc)
        # buscador: salta a la COINCIDENCIA siguiente a partir del
        # cursor y, si no queda ninguna, vuelve a empezar por arriba
        caja_busq = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                            spacing=8)
        self.entrada_busq = Gtk.Entry(hexpand=True,
                                      placeholder_text="Buscar en el manual…")
        self.entrada_busq.connect("activate", self._buscar)
        caja_busq.append(self.entrada_busq)
        caja_busq.append(fila_boton("Buscar", self._buscar))
        marco_busq = Gtk.Frame()
        marco_busq.set_child(caja_busq)
        self.append(marco_busq)

    def _render_manual(self, buf, texto):
        """Render Markdown ligero, a medida del MANUAL.md del paquete:
        cabeceras por niveles (tamaño y color), bloques de código con
        fondo, tablas ALINEADAS en monoespaciada (sin salto de línea
        para no descuadrarlas), citas sangradas y en gris, líneas
        horizontales, y `código` /**negrita** visibles en el texto.
        No pretende ser un visor completo, solo verse bien."""

        def tag(**props):
            return buf.create_tag(**props)

        t = {
            "h1": tag(weight=Pango.Weight.BOLD, scale=1.35,
                      foreground="#1e293b", pixels_above_lines=22,
                      pixels_below_lines=8),
            "h2": tag(weight=Pango.Weight.BOLD, scale=1.18,
                      foreground="#1e3a8a", pixels_above_lines=18,
                      pixels_below_lines=6),
            "h3": tag(weight=Pango.Weight.BOLD, scale=1.05,
                      foreground="#334155", pixels_above_lines=12,
                      pixels_below_lines=4),
            "vineta": tag(left_margin=18),
            "cita": tag(left_margin=18, right_margin=18,
                        foreground="#64748b", style=Pango.Style.ITALIC),
            "codigo": tag(family="Monospace", background="#f1f5f9"),
            "bloque": tag(family="Monospace", background="#f8fafc",
                          left_margin=10, right_margin=10,
                          wrap_mode=Gtk.WrapMode.NONE),
            "tabla": tag(family="Monospace",
                         wrap_mode=Gtk.WrapMode.NONE),
            "tablacab": tag(family="Monospace", weight=Pango.Weight.BOLD,
                            foreground="#1e3a8a",
                            wrap_mode=Gtk.WrapMode.NONE),
            "lin": tag(foreground="#cbd5e1"),
            "neg": tag(weight=Pango.Weight.BOLD),
        }
        patron = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*)")

        def con_formato(cad, base):
            """Inserta una línea procesando `código` y **negrita**
            sin perder el formato base (viñeta, cita, normal)."""
            for trozo in patron.split(cad):
                if not trozo:
                    continue
                fin = buf.get_end_iter()
                if trozo.startswith("`") and trozo.endswith("`"):
                    buf.insert_with_tags(
                        fin, trozo[1:-1], *[x for x in (base, t["codigo"])
                                            if x is not None])
                elif trozo.startswith("**") and trozo.endswith("**"):
                    buf.insert_with_tags(
                        fin, trozo[2:-2], *[x for x in (base, t["neg"])
                                            if x is not None])
                else:
                    if base is not None:
                        buf.insert_with_tags(fin, trozo, base)
                    else:
                        buf.insert(fin, trozo)

        en_bloque = False
        tabla: list[list[str]] = []

        def volcar_tabla():
            if not tabla:
                return
            anchos = [max(len(f[i]) for f in tabla)
                      for i in range(len(tabla[0]))]
            for n, fila in enumerate(tabla):
                render = "  ".join(cel.ljust(ancho)
                                   for cel, ancho in zip(fila, anchos))
                buf.insert_with_tags(
                    buf.get_end_iter(), render + "\n", t["tabla"] if n
                    else t["tablacab"])
            buf.insert(buf.get_end_iter(), "\n")
            tabla.clear()

        for linea in texto.splitlines():
            fin = buf.get_end_iter()
            if linea.strip().startswith("```"):
                volcar_tabla()
                en_bloque = not en_bloque
                continue
            if en_bloque:
                buf.insert_with_tags(fin, linea + "\n", t["bloque"])
                continue
            if linea.lstrip().startswith("|"):
                celdas = [c.strip() for c in
                          linea.strip().strip("|").split("|")]
                if all(c and set(c) <= {"-", ":"} for c in celdas):
                    continue          # fila separadora de la tabla
                tabla.append(celdas)  # se vuelca al acabar la tabla
                continue
            volcar_tabla()
            # volcar la tabla (si la había) MODIFICA el buffer y
            # deja caducado el iterador de arriba: hay que refrescarlo
            # (GTK avisa de «Invalid text buffer iterator» si no)
            fin = buf.get_end_iter()
            if not linea.strip():
                buf.insert(fin, "\n")
                continue
            nivel = len(linea) - len(linea.lstrip("#"))
            if 0 < nivel <= 3:
                buf.insert_with_tags(
                    fin, linea.lstrip("#").strip() + "\n", t["h" + str(nivel)])
                continue
            if linea.lstrip().startswith("> "):
                con_formato(linea.lstrip()[2:], t["cita"])
                buf.insert(buf.get_end_iter(), "\n")
                continue
            if linea.lstrip().startswith(("- ", "* ")):
                buf.insert(fin, "•  ")
                con_formato(linea.lstrip()[2:], t["vineta"])
                buf.insert(buf.get_end_iter(), "\n")
                continue
            if len(linea) >= 3 and set(linea.strip()) == {"-"}:
                buf.insert_with_tags(
                    fin, "─" * 48 + "\n", t["lin"])
                continue
            con_formato(linea, None)
            buf.insert(buf.get_end_iter(), "\n")
        volcar_tabla()

    def _buscar(self, *_):
        """Salta a la siguiente coincidencia (sin distinguir mayúsculas)
        a partir del cursor; si no hay más, desde el principio; si no
        hay ninguna, avisa con un toast y deja el cursor donde estaba."""
        texto = self.entrada_busq.get_text().strip().lower()
        if not texto:
            return
        buf = self.vista.get_buffer()
        contenido = buf.get_text(buf.get_start_iter(), buf.get_end_iter(),
                                 False).lower()
        desde = buf.get_iter_at_mark(buf.get_insert()).get_offset() + 1
        pos = contenido.find(texto, desde)
        if pos < 0:
            pos = contenido.find(texto)
        if pos < 0:
            self.ventana.toast("✖ «" + texto + "» no aparece en el manual.")
            return
        inicio = buf.get_iter_at_offset(pos)
        buf.place_cursor(inicio)
        fin = buf.get_iter_at_offset(pos + len(texto))
        buf.select_range(inicio, fin)
        self.vista.grab_focus()
        GLib.idle_add(self.vista.scroll_to_iter, inicio, 0.1, False, 0.0, 0.3)


# ---------------------------------------------------------------- ventana

class VentanaPrincipal(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Control Center — Optimizador de sistema")
        self.set_default_size(1000, 680)

        malla = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.set_child(malla)

        self.pila = Gtk.Stack(hexpand=True, vexpand=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        sidebar = Gtk.StackSidebar(vexpand=True)
        sidebar.add_css_class("sidebar")
        sidebar.set_stack(self.pila)

        constructor = {
            "dashboard": PanelDashboard,
            "limpiador": PanelLimpiador,
            "servicios": PanelServicios,
            "repositorios": PanelRepositorios,
            "procesos": PanelProcesos,
            "inicio": PanelInicio,
            "discos": PanelDiscos,
            "red": PanelRed,
            "paquetes": PanelPaquetes,
            "manual": PanelManual,
            "acerca": PanelAcerca,
        }
        for titulo, clave in PANEL_INFOS:
            panel = constructor[clave](self)
            scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_child(panel)
            self.pila.add_titled(scroll, clave, titulo)

        malla.append(sidebar)
        malla.append(self.pila)

    # «Acerca de» dejó de ser un botón de la barra superior: en
    # algunos escritorios el AboutDialog de GTK 4 no llegaba a
    # verse al pulsarlo. Ahora es la última herramienta del lateral
    # (PanelAcerca): una página normal, sin diálogos.
        barra = Gtk.HeaderBar()
        # título con clase propia: sobre el azul oscuro hay que
        # FIJAR blanco y peso fuerte porque el CSS de la headerbar
        # no siempre alcanza al title widget en todos los temas
        lbl_titulo = Gtk.Label(label="Control Center")
        lbl_titulo.set_css_classes(["titulo-ventana"])
        barra.set_title_widget(lbl_titulo)
        # botones de ventana estilo mac («semáforo»): se esconden
        # los nativos de la headerbar y se pintan tres círculos de
        # color; el glifo (– □ ✕) solo aparece al pasar el ratón
        barra.set_show_title_buttons(False)
        controles = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                            spacing=4)
        # CLAVE: la headerbar reparte su ALTURA completa entre los
        # hijos y, con el valign por omisión (FILL), los botones se
        # estiraban en vertical (pill en vez de círculo)
        controles.set_valign(Gtk.Align.CENTER)
        controles.set_margin_start(4)
        controles.set_margin_end(2)
        claves = {"ctl-minimizar": "Minimizar",
                  "ctl-maximizar": "Maximizar",
                  "ctl-cerrar": "Cerrar"}
        # «clicked» pasa el botón como argumento: lambdas para no
        # arrastrarlo a minimize/maximize/close (no lo admiten)
        botones = []
        if hasattr(self, "minimize"):
            botones.append(("ctl-minimizar", "–",
                            lambda *_: self.minimize()))
        botones.append(("ctl-maximizar", "□",
                        lambda *_: self._conmutar_maximizar()))
        botones.append(("ctl-cerrar", "✕", lambda *_: self.close()))
        for clase, glifo, al_pulsar in botones:
            b = Gtk.Button(label=glifo)
            b.set_css_classes(["ctl", clase])
            # tamaño FIJO por código: aunque el tema imponga anchos o
            # altos mínimos de botón, el círculo no se deforma
            b.set_size_request(18, 18)
            b.set_valign(Gtk.Align.CENTER)
            b.set_halign(Gtk.Align.CENTER)
            b.set_tooltip_text(claves[clase])
            b.connect("clicked", al_pulsar)
            controles.append(b)
        barra.pack_end(controles)
        self.set_titlebar(barra)

    def _conmutar_maximizar(self, *_):
        """El verde del semáforo: maximiza, o restaura si ya está
        maximizada."""
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def toast(self, texto):
        """Aviso discreto no modal; se cierra solo al pulsar o con el botón."""
        dlg = Gtk.MessageDialog(transient_for=self, modal=False,
                                destroy_with_parent=True,
                                message_type=Gtk.MessageType.INFO,
                                buttons=Gtk.ButtonsType.CLOSE, text=texto)
        dlg.connect("response", lambda d, *_: d.destroy())
        dlg.show()


def al_activar(app):
    win = VentanaPrincipal(app)
    proveedor = Gtk.CssProvider()
    proveedor.load_from_data(CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        win.get_display(), proveedor, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    win.present()


def main() -> None:
    import os
    # --version sin abrir GUI (ni requerir pantalla): igual que el
    # diálogo «Acerca de», autor y versión del paquete instalado
    if "--version" in sys.argv[1:]:
        print(f"control-center {version_instalada()}")
        print("2026 Esteban M. Navas Martín <algodelinux@gmail.com>")
        print("Licencia GNU GPL version 3")
        return
    # mensajes claros para sesiones SSH o sin bus gráfico
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        sys.exit(
            "No hay pantalla gráfica disponible.\n"
            "  Ejecuta control-center en tu escritorio (GNOME/XFCE),\n"
            "  o activa la redirección X en SSH: ssh -X usuario@servidor\n"
        )
    # Método de entrada: en X11, GTK 4 puede elegir «ibus» aunque el
    # bus esté muerto o inalcanzable, y con el bus caído las teclas NO
    # llegan a ningún Entry (el cursor aparece, pero no se escribe:
    # «IBUS-WARNING: Unable to connect to ibus»). Las comprobaciones
    # de «¿estará vivo?» no bastaron: no se puede adivinar desde fuera.
    # NOTA GTK 4: el módulo «xim» NO EXISTE en GTK 4 (era de GTK 3):
    # fijarlo produce «No IM module matching GTK_IM_MODULE=xim found»
    # y GTK cae de nuevo a ibus. El valor correcto en GTK 4 es
    # «simple»: el contexto de entrada integrado, que no depende de
    # ningún demonio y soporta la tecla Compose y las teclas muertas.
    # Solución firme: en X11 se arranca SIEMPRE con «simple» (el
    # contexto integrado de GTK 4: sin demonios, con Compose y
    # teclas muertas). Un matiz importante: en sesiones con
    # im-config/IBus la variable GTK_IM_MODULE SUELE ESTAR FIJADA a
    # «ibus» (la exporta el perfil del escritorio), y con ese valor la
    # excepción «salvo método fijado por el usuario» desactivaba el
    # remedio justo cuando hace falta (bus muerto). Por eso «ibus»
    # también se sustituye; «xim» se sustituye igualmente porque en
    # GTK 4 no existe y rompería el teclado. Cualquier OTRO método
    # fijado por el usuario se respeta, igual que STACER_NO_IM=1
    # (o el antiguo STACER_NO_XIM=1) para dejar el comportamiento
    # de GTK.
    if (os.environ.get("STACER_IM") != "1"
            and not os.environ.get("WAYLAND_DISPLAY")
            and os.environ.get("GTK_IM_MODULE") in (None, "ibus", "xim")
            and "simple" not in (os.environ.get("GTK_IM_MODULE") or "")
            and not os.environ.get("STACER_NO_IM")
            and not os.environ.get("STACER_NO_XIM")):
        os.environ["STACER_IM"] = "1"
        os.environ["GTK_IM_MODULE"] = "simple"
        # en silencio: el ajuste del método de entrada no debe
        # ensuciar el terminal al arrancar (si algo va mal se puede
        # ver con STACER_DEBUG=1)
        if os.environ.get("STACER_DEBUG"):
            print("Control Center: arrancando con el método de entrada "
                  "«simple» de GTK 4.", file=sys.stderr)
        os.execv(sys.executable, [sys.executable, *sys.argv])
    if os.environ.get("STACER_DEBUG"):
        print(f"Control Center: método de entrada GTK: "
              f"{os.environ.get('GTK_IM_MODULE') or '(automático de GTK)'}",
              file=sys.stderr)
    try:
        import gi as _gi
        _gi.require_version("Gio", "2.0")
        from gi.repository import Gio
        # NON_UNIQUE: evita el registro unico en el bus D-Bus, que
        # expira en sesiones SSH sin bus (Failed to register: timeout)
        flags = Gio.ApplicationFlags.NON_UNIQUE
    except (ImportError, ValueError):
        flags = 0
    app = Gtk.Application.new("org.aulasmentor.controlcenter", flags)
    app.connect("activate", al_activar)
    sys.exit(app.run(None))


if __name__ == "__main__":
    main()
