
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Programas de inicio (inspirado en StartupAppsPage de Stacer)

Lee los ficheros .desktop de ~/.config/autostart/ y permite listar,
activar, desactivar, eliminar y crear programas de inicio.

Uso:
  python3 inicio.py                                    -> lista los programas
  python3 inicio.py --desactivar "NombreDeApp"         -> inhabilita
  python3 inicio.py --activar "NombreDeApp"            -> habilita
  python3 inicio.py --eliminar "NombreDeApp"          -> borra el .desktop
  python3 inicio.py --anadir "Nombre" "comando ..."   -> crea uno nuevo

La lógica de activación replica StartupAppsPage::loadApps:
  - Hidden=true        -> desactivado
  - en otro caso       -> X-GNOME-Autostart-enabled=true/false decide
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

AUTOSTART_DIR = Path.home() / ".config/autostart"

NAME_RE = re.compile(r"^Name(?:\[[^\]]+\])?\s*=\s*(.*)$", re.IGNORECASE)
HIDDEN_RE = re.compile(r"^Hidden\s*=\s*(.*)$", re.IGNORECASE)
GNOME_ENABLED_RE = re.compile(r"^X-GNOME-Autostart-enabled\s*=\s*(.*)$", re.IGNORECASE)
EXEC_RE = re.compile(r"^Exec\s*=\s*(.*)$", re.IGNORECASE)


@dataclass
class StartupApp:
    """Equivalente a la clase StartupApp de Stacer."""
    name: str
    enabled: bool
    exec_: str
    file_path: Path


def read_desktop_values(path: Path) -> dict[str, str]:
    """Extrae Name / Hidden / X-GNOME-Autostart-enabled / Exec (como Utilities::getDesktopValue)."""
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        for key, rx in (
            ("name", NAME_RE), ("hidden", HIDDEN_RE),
            ("gnome_enabled", GNOME_ENABLED_RE), ("exec", EXEC_RE),
        ):
            if m := rx.match(line):
                values[key] = m.group(1).strip()
    return values


def is_enabled(values: dict[str, str]) -> bool:
    """Replica la lógica de loadApps():
    si hay 'Hidden' manda; si no, decide X-GNOME-Autostart-enabled."""
    if "hidden" in values:
        return values["hidden"].lower() != "true"
    return values.get("gnome_enabled", "").lower() == "true"


def load_apps(autostart_dir: Path = AUTOSTART_DIR) -> list[StartupApp]:
    """Equivalente a StartupAppsPage::loadApps."""
    if not autostart_dir.is_dir():
        return []
    apps = []
    for f in sorted(autostart_dir.glob("*.desktop")):
        try:
            values = read_desktop_values(f)
        except (PermissionError, UnicodeDecodeError):
            continue
        name = values.get("name", "")
        if name:  # solo con nombre (igual que el original)
            apps.append(StartupApp(
                name=name,
                enabled=is_enabled(values),
                exec_=values.get("exec", ""),
                file_path=f,
            ))
    return apps


def set_enabled(app: StartupApp, enabled: bool, autostart_dir: Path = AUTOSTART_DIR) -> bool:
    """Activa/desactiva escribiendo Hidden (como hace StartupApp al conmutar)."""
    if not app.file_path.exists():
        return False
    lines = app.file_path.read_text().splitlines()
    hidden_line = f"Hidden={'false' if enabled else 'true'}"
    for i, line in enumerate(lines):
        if HIDDEN_RE.match(line):
            lines[i] = hidden_line
            break
    else:
        lines.append(hidden_line)
    (autostart_dir / app.file_path.name).write_text("\n".join(lines) + "\n")
    return True


def delete(app: StartupApp) -> bool:
    """Equivalente a StartupApp::deleteApp."""
    try:
        app.file_path.unlink()
        return True
    except FileNotFoundError:
        return False


def add_app(name: str, command: str, autostart_dir: Path = AUTOSTART_DIR) -> Path:
    """Equivalente a StartupAppEdit (crea un .desktop nuevo)."""
    autostart_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower() or "app"
    path = autostart_dir / f"{slug}.desktop"
    path.write_text(
        "[Desktop Entry]\n"
        f"Type=Application\n"
        f"Name={name}\n"
        f"Exec={command}\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    return path


def find_app(apps: list[StartupApp], needle: str) -> StartupApp | None:
    needle = needle.lower()
    for app in apps:
        if needle in app.name.lower() or needle in app.file_path.stem.lower():
            return app
    return None


def print_table(apps: list[StartupApp]) -> None:
    print(f"Aplicaciones al inicio ({len(apps)})\n")
    print(f"{'ESTADO':<13} {'NOMBRE':<28} FICHERO / COMANDO")
    print("-" * 100)
    for a in apps:
        state = "✅ activado" if a.enabled else "⛔ desactivado"
        print(f"{state:<13} {a.name:<28} {a.exec_ or a.file_path.name}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Programas de inicio estilo Stacer (reescritura en Python)."
    )
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--desactivar", metavar="APP", help="inhabilitar la aplicación de inicio")
    g.add_argument("--activar", metavar="APP", help="habilitar la aplicación de inicio")
    g.add_argument("--eliminar", metavar="APP", help="borrar la entrada .desktop")
    g.add_argument("--anadir", nargs=2, metavar=("NOMBRE", "COMANDO"),
                   help="crear un programa de inicio nuevo")
    args = parser.parse_args()

    apps = load_apps()

    if args.anadir:
        name, command = args.anadir
        path = add_app(name, command)
        print(f"✔ Creado: {path}")
        return

    target = args.activar or args.desactivar or args.eliminar
    if target:
        app = find_app(apps, target)
        if not app:
            sys.exit(f"✖ No hay ninguna aplicación de inicio que coincida con «{target}».")
        if args.activar:
            print(("✔" if set_enabled(app, True) else "✖") + f" Activada: {app.name}")
        elif args.desactivar:
            print(("✔" if set_enabled(app, False) else "✖") + f" Desactivada: {app.name}")
        elif args.eliminar:
            print(("✔" if delete(app) else "✖") + f" Eliminada: {app.name}")
        return

    print_table(apps)


if __name__ == "__main__":
    main()
