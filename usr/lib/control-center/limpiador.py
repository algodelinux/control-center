

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Limpiador de sistema (inspirado en Stacer, https://github.com/QuentiumYT/Stacer)

Reescritura en Python del módulo "System Cleaner" de Stacer.
Categorías gestionadas (fiel al original):
  - Caché de paquetes  (APT: /var/cache/apt/archives, Pacman: /var/cache/pacman/pkg)
  - Informes de fallos (/var/crash)
  - Registros          (ficheros de /var/log, sin directorios)
  - Caché de apps      (~/.cache + cachés comunes: npm, m2, gradle, cargo, expo,
                        y Cache/GPUCache/Code Cache/DawnCache en ~/.config/*;
                        excluye ~/.cache/p10k)
  - Papelera           (~/.local/share/Trash/{expunged,files,info})

Uso:
  python3 limpiador.py                -> TUI con Textual (requiere: pip install textual)
  python3 limpiador.py --cli          -> modo texto simple (solo biblioteca estándar)
  python3 limpiador.py --cli --limpiar -> limpia lo encontrado (pide confirmación)

La eliminación de rutas del sistema se eleva con pkexec por la
pasarela polkit propia (una contraseña por sesión).
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path.home()

# ---------------------------------------------------------------- utilidades


def format_bytes(n: int) -> str:
    """Equivalente a FormatUtil::formatBytes de Stacer."""
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{n} B"


def get_size(path: Path) -> int:
    """Equivalente a FileUtil::getFileSize (recursivo para directorios).
    Optimizado: os.scandir en vez de stat por fichero y sin seguir enlaces
    simbólicos, para evitar bucles infinitos en ciclos de symlinks."""
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            if current.is_symlink():
                continue
            if current.is_file():
                total += current.stat().st_size
            elif current.is_dir():
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                total += entry.stat().st_size
                        except (PermissionError, FileNotFoundError):
                            pass
        except (PermissionError, FileNotFoundError, OSError):
            pass
    return total


def apt_cache_dir() -> Path | None:
    """Detecta el gestor de paquetes, como PackageTool de Stacer."""
    for cmd, d in (
        ("apt-get", Path("/var/cache/apt/archives")),
        ("pacman", Path("/var/cache/pacman/pkg")),
        ("dnf", Path("/var/cache/dnf")),
        ("yum", Path("/var/cache/yum")),
    ):
        if shutil.which(cmd) and d.is_dir():
            return d
    return None


# (org.aulasmentor.controlcenter.elevar, auth_admin_keep) recuerda la
# contraseña durante la sesión; pkexec rm directo no está cubierto por
# esa regla y por eso el limpiador podía pedir la contraseña una vez
# por categoría.
AYUDANTE = "/usr/lib/control-center/cc-priv"


def elevar(guion: str) -> None:
    """Ejecuta un guion como root por la pasarela polkit propia;
    si el módulo corre suelto (sin paquete), pkexec genérico."""
    if os.path.exists(AYUDANTE):
        subprocess.run(["pkexec", AYUDANTE, guion], check=True)
    else:
        subprocess.run(["pkexec", guion], check=True)


def sudo_exec(ordenes: list[str]) -> None:
    """Aplica las órdenes como root en UN guion por la pasarela
    (antes: pkexec rm …, acción polkit distinta cada vez)."""
    with tempfile.TemporaryDirectory(prefix="cc-limp-") as tmp:
        guion = Path(tmp) / "operar.sh"
        guion.write_text("#!/bin/sh\nset -e\n" + "\n".join(ordenes) + "\n",
                         encoding="utf-8")
        guion.chmod(0o755)
        elevar(str(guion))


# -------------------------------------------------------------------- modelo


@dataclass
class Entry:
    """Un fichero/directorio candidato a limpieza."""
    path: Path
    size: int

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class Category:
    """Una categoría de limpieza (p. ej. 'Caché de paquetes').

    'custom', si se da, es una limpieza especial por ÓRDENES (snap
    remove, journalctl --vacuum…) en lugar de borrar rutas con rm:
    recibe la lista de entradas y devuelve los bytes liberados.
    """
    key: str
    title: str
    entries: list[Entry] = field(default_factory=list)
    custom: object = None

    @property
    def total(self) -> int:
        return sum(e.size for e in self.entries)

    @property
    def whole_dir(self) -> bool:
        """True si la limpieza afecta al directorio completo (papelera)."""
        return self.key == "trash"

    def clean(self) -> int:
        """Elimina las entradas marcadas. Devuelve bytes liberados.
        Optimizado: intenta borrado directo y agrupa en UN SOLO pkexec las
        rutas con permisos insuficientes (antes pedía la contraseña por fichero)."""
        if self.custom is not None:   # limpieza por órdenes (no rm)
            return int(self.custom(self.entries))
        freed = 0
        usuario, sudo_pendientes = [], []
        for entry in self.entries:
            freed += entry.size
            if self.whole_dir:
                # Igual que Stacer: borra expunged/, files/ e info/ (papelera del usuario)
                for sub in ("expunged", "files", "info"):
                    target = entry.path / sub
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True,)
                continue
            usuario.append(entry.path)

        for p in usuario:
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
            except PermissionError:
                sudo_pendientes.append(p)

        if sudo_pendientes:
            try:
                sudo_exec(
                    [f"rm -rf {shlex.quote(str(p))}"
                     for p in sudo_pendientes])
            except subprocess.CalledProcessError as exc:
                print(f"  ! No se pudieron eliminar: {sudo_pendientes}: {exc}",
                      file=sys.stderr)
        return freed


# --------------------------------------------------------------- escaneadores


def scan_package_caches() -> list[Entry]:
    cache = apt_cache_dir()
    if not cache:
        return []
    # 'lock' y 'partial' son internos de APT y nunca deben borrarse
    return [
        Entry(p, get_size(p))
        for p in sorted(cache.iterdir())
        if p.is_file() and p.name not in ("lock", "partial")
    ]


def scan_crash_reports() -> list[Entry]:
    d = Path("/var/crash")
    if not d.is_dir():
        return []
    return [Entry(p, get_size(p)) for p in sorted(d.iterdir()) if p.is_file()]


def scan_app_logs() -> list[Entry]:
    d = Path("/var/log")
    if not d.is_dir():
        return []
    # Solo ficheros, no directorios (igual que Stacer)
    return [Entry(p, get_size(p)) for p in sorted(d.iterdir()) if p.is_file()]


def scan_app_caches() -> list[Entry]:
    found: list[Path] = []
    main_cache = HOME / ".cache"
    if main_cache.is_dir():
        found.extend(p for p in main_cache.iterdir())

    # Cachés comunes
    common = [
        HOME / ".npm/_cacache",
        HOME / ".bun/install/cache",
        HOME / ".m2/repository",
        HOME / ".gradle/caches",
        HOME / ".cargo/registry",
        HOME / ".expo/versions-cache",
        HOME / ".expo/native-modules-cache",
    ]
    found.extend(p for p in common if p.exists())

    # Cache / GPUCache / Code Cache / DawnCache dentro de ~/.config/*
    config = HOME / ".config"
    if config.is_dir():
        for folder in config.iterdir():
            for sub in ("Cache", "GPUCache", "Code Cache", "DawnCache"):
                target = folder / sub
                if target.is_dir():
                    found.append(target)

    # Exclusiones (igual que Stacer)
    excluded = str(HOME / ".cache/p10k")
    found = [p for p in found if excluded not in str(p)]

    entries = []
    seen = set()
    for p in sorted(set(found)):
        if str(p) not in seen:
            seen.add(str(p))
            entries.append(Entry(p, get_size(p)))
    return entries


def scan_trash() -> list[Entry]:
    trash = HOME / ".local/share/Trash"
    if not trash.is_dir():
        return []
    size = sum(
        get_size(trash / s) for s in ("expunged", "files", "info")
        if (trash / s).exists()
    )
    return [Entry(trash, size)] if size else []


def scan_snap_old() -> list[Entry]:
    # Revisiones ANTIGUAS de cada snap (las marcadas 'disabled' de
    # 'snap list --all': cada una ocupa su .snap en /var/lib/snapd/)
    # más la caché de descargas de snapd. Solo aparacen si hay snap.
    if not shutil.which("snap"):
        return []
    try:
        salida = subprocess.run(["snap", "list", "--all"],
                                 capture_output=True, text=True,
                                 timeout=60).stdout
    except Exception:  # noqa: BLE001
        return []
    entradas: list[Entry] = []
    snaps_dir = Path("/var/lib/snapd/snaps")
    for linea in salida.splitlines()[1:]:
        partes = linea.split()
        if len(partes) >= 6 and partes[-1] == "disabled":
            f = snaps_dir / f"{partes[0]}_{partes[2]}.snap"
            entradas.append(Entry(f, get_size(f) if f.exists() else 0))
    cache = Path("/var/lib/snapd/cache")
    if cache.is_dir():
        for fich in sorted(cache.iterdir()):
            if fich.is_file():
                entradas.append(Entry(fich, get_size(fich)))
    return entradas


def _limpiar_snaps(entradas: list[Entry]) -> int:
    # quita cada revisión antigua con 'snap remove --revision=N name'
    # y borra la caché de snapd; todo en UNA sola elevación.
    ordenes, total = [], 0
    for e in entradas:
        if e.path.name.endswith(".snap"):
            nombre, _, rev = e.path.name[:-5].rpartition("_")
            if nombre and rev.isdigit():
                ordenes.append("snap remove --revision="
                               f"{rev} {shlex.quote(nombre)}")
        else:
            ordenes.append(f"rm -f -- {shlex.quote(str(e.path))}")
        total += e.size
    if ordenes:
        sudo_exec(ordenes)
    return total


def _journal_bytes() -> int:
    # Cuánto ocupa el journal: primero con 'journalctl --disk-usage'
    # (funciona sin root si estás en el grupo systemd-journal), y si
    # no se puede leer, sumando /var/log/journal.
    if shutil.which("journalctl"):
        try:
            salida = subprocess.run(["journalctl", "--disk-usage"],
                                    capture_output=True, text=True,
                                    timeout=60).stdout
            # «take up 1.4G in the…» / «ocupan 3,9G en el…»:
            # la unidad va sola, sin B, delante de in/en
            m = re.search(r"([\d.,]+)\s*([KMGT]?)i?B?\s+(?:in|en)\b",
                          salida)
            if m:
                num = float(m.group(1).replace(",", "."))
                mult = {"": 1, "K": 1024, "M": 1024 ** 2,
                        "G": 1024 ** 3, "T": 1024 ** 4}[m.group(2)]
                return int(num * mult)
        except Exception:  # noqa: BLE001
            pass
    d = Path("/var/log/journal")
    return get_size(d) if d.is_dir() else 0


def scan_journal() -> list[Entry]:
    # Journal de systemd (/var/log/journal): se limpia con
    # journalctl --vacuum-time, NUNCA borrando ficheros a mano.
    # La estimación solo cuenta lo que vacuum PUEDE liberar (ver
    # _journal_recuperable): prometer todo el tamaño del journal
    # hacía que «faltarán» megas al limpiar, porque el vacuum deja
    # intacto el journal de los últimos 7 días.
    if not shutil.which("journalctl"):
        return []
    total = _journal_recuperable()
    return [Entry(Path("/var/log/journal"), total)] if total else []


def _journal_recuperable(retencion_dias: int = 7) -> int:
    """Bytes que vacuum-time puede liberar de verdad.

    systemd solo borra ficheros de journal ENTEROS (rotados; el
    activo no se toca nunca), así que la estimación suma los
    ficheros cuya última escritura sea anterior al corte: si un
    fichero lleva 7 días sin escribirse, todas sus entradas son
    viejas y el vacuum lo elimina. journalctl no ofrece medir el
    efecto previo, así que el mtime del fichero es la aproximación
    documentada; lo liberado real se mide antes/después al limpiar.
    """
    base = Path("/var/log/journal")
    if not base.is_dir():
        return 0
    corte = time.time() - retencion_dias * 86400
    total = 0
    for ruta in base.glob("*/*.journal*"):
        try:
            st = ruta.stat()
        except OSError:
            continue            # fichero que desaparece a mitad: ignorar
        if st.st_mtime < corte:
            total += st.st_size
    return total


def _limpiar_journal(_entradas: list[Entry]) -> int:
    # poda los registros con más de 7 días en UNA elevación y
    # devuelve lo liberado MEDIDO (antes - después).
    antes = _journal_bytes()
    sudo_exec(["journalctl --vacuum-time=7d"])
    return max(antes - _journal_bytes(), 0)


ALL_CATEGORIES = [
    ("packages", "Caché de paquetes", scan_package_caches),
    ("crash", "Informes de fallos", scan_crash_reports),
    ("logs", "Registros de aplicaciones", scan_app_logs),
    ("cache", "Caché de aplicaciones", scan_app_caches),
    ("trash", "Papelera", scan_trash),
    ("snaps", "Revisiones antiguas de snap", scan_snap_old),
    ("journal", "Journal de systemd", scan_journal),
]


def scan(selected: list[str] | None = None) -> list[Category]:
    """Escanea las categorías indicadas (o todas si selected es None)."""
    results = []
    for key, title, fn in ALL_CATEGORIES:
        if selected is None or key in selected:
            entries = fn()
            if entries:
                cat = Category(key, title, entries)
                if key == "snaps":      # limpieza por órdenes, no rm
                    cat.custom = _limpiar_snaps
                elif key == "journal":
                    cat.custom = _limpiar_journal
                results.append(cat)
    return results


# --------------------------------------------------------------- modo CLI


def run_cli(do_clean: bool) -> None:
    cats = scan()
    if not cats:
        print("✔ Sistema limpio: no se ha encontrado nada que borrar.")
        return

    grand = 0
    for cat in cats:
        print(f"\n== {cat.title} ({len(cat.entries)}) ==")
        for e in cat.entries:
            print(f"   {e.name:<50} {format_bytes(e.size):>10}")
        grand += cat.total
    print(f"\nTamaño total: {format_bytes(grand)}")

    if not do_clean:
        print("Sugerencia: usa --limpiar para eliminarlos.")
        return

    answer = input("\n¿Eliminar todo lo listado? [s/N] ")
    if answer.strip().lower() not in ("s", "si", "sí", "y", "yes"):
        print("Cancelado, no se ha borrado nada.")
        return
    freed = sum(c.clean() for c in cats)
    print(f"✔ Liberados {format_bytes(freed)}.")


# --------------------------------------------------------------- modo TUI


def run_tui() -> None:
    try:
        from textual.app import App, ComposeResult
        from textual.widgets import (
            Checkbox, Footer, Header, Label, Static, Tree
        )
    except ImportError as exc:
        sys.exit(
            "La interfaz TUI necesita Textual (import fallido).\n"
            f"  Motivo real: {exc}\n"
            "  Instala: sudo apt install python3-textual (o pip install textual)\n"
            "O usa el modo CLI: python3 limpiador.py --cli"
        )

    class LimpiadorApp(App):
        TITLE = "Limpiador de sistema"
        BINDINGS = [
            ("s", "escanear", "Escanear"),
            ("ctrl+l", "limpiar", "Limpiar marcados"),
            ("space", "toggle_marca", "Marcar/desmarcar"),
        ]
        CSS = """
        Tree { border: round $primary; height: 1fr; }
        #status { height: auto; padding: 1 2; }
        """

        def __init__(self) -> None:
            super().__init__()
            self.categories: dict[str, Category] = {}
            self.selected_nodes: dict[str, set[str]] = {}

        def compose(self) -> ComposeResult:
            yield Header()
            for key, title, _ in ALL_CATEGORIES:
                yield Checkbox(title, id=f"chk-{key}")
            yield Static("", id="status")
            yield Tree("Resultados del análisis", id="results")
            yield Footer()

        def on_mount(self) -> None:
            tree = self.query_one("#results", Tree)
            tree.show_root = False
            tree.guide_depth = 3

        def _status(self, text: str) -> None:
            self.query_one("#status", Static).update(text)

        def action_scan(self) -> None:
            self._status("Analizando el sistema…")
            sel = [
                key for key, _, _ in ALL_CATEGORIES
                if self.query_one(f"#chk-{key}", Checkbox).value
            ] or None
            cats = scan(sel)

            tree = self.query_one("#results", Tree)
            tree.clear_nodes()
            self.categories = {c.key: c for c in cats}
            self.selected_nodes = {}

            for cat in cats:
                branch = tree.root.add(
                    f"{cat.title} ({len(cat.entries)}) — {format_bytes(cat.total)}",
                    expand=True,
                )
                for e in cat.entries:
                    node = branch.add_leaf(
                        f"{e.name} — {format_bytes(e.size)}"
                    )
                    node.data = (cat.key, str(e.path))

            total = sum(c.total for c in cats)
            self._status(
                f"Análisis completo ✔  Tamaño total recuperable: {format_bytes(total)}  "
                "(Espacio: marcar ficheros · Ctrl+L: limpiar marcados)"
            )

        def action_toggle_marca(self) -> None:
            tree = self.query_one("#results", Tree)
            node = tree.cursor_node
            if node is None or node.data is None:
                return
            cat_key, path = node.data
            self.selected_nodes.setdefault(cat_key, set())
            marks = self.selected_nodes[cat_key]
            if path in marks:
                marks.discard(path)
                node.set_label(node.label.replace(" ✔", ""))
            else:
                marks.add(path)
                node.set_label(f"{node.label} ✔")

        def action_limpiar(self) -> None:
            if not any(marks for marks in self.selected_nodes.values()):
                self._status("No has marcado ningún fichero (usa Espacio sobre cada fila).")
                return
            freed = 0
            for cat in self.categories.values():
                marks = self.selected_nodes.get(cat.key, set())
                to_clean = {str(e.path) for e in cat.entries} & marks
                if not to_clean:
                    continue
                cat.entries = [e for e in cat.entries if str(e.path) in to_clean]
                freed += cat.clean()
            self.selected_nodes = {}
            self._status(f"✔ Limpiado: {format_bytes(freed)} liberados.")
            self.action_scan()

    app = LimpiadorApp()
    app.run()


# ----------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Limpiador de sistema estilo Stacer (reescritura en Python)."
    )
    parser.add_argument("--cli", action="store_true",
                        help="modo texto simple (sin Textual)")
    parser.add_argument("--limpiar", action="store_true",
                        help="en modo CLI, limpia tras confirmar")
    args = parser.parse_args()

    if args.cli:
        run_cli(args.limpiar)
    else:
        run_tui()


if __name__ == "__main__":
    main()
