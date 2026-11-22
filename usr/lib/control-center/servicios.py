
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestión de servicios systemd (inspirado en ServiceTool de Stacer)

Uso:
  python3 servicios.py                        -> lista los servicios
  python3 servicios.py nginx                  -> estado detallado de un servicio
  python3 servicios.py --accion enable nginx  -> habilita 'nginx'
  python3 servicios.py --accion disable nginx -> deshabilita
  python3 servicios.py --accion start nginx   -> arranca
  python3 servicios.py --accion stop nginx    -> detiene

Las acciones que modifican el sistema usan pkexec (igual que Stacer).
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
from pathlib import Path


def run(cmd: list[str]) -> str:
    """Ejecuta un comando y devuelve su salida (échale la culpa a command_util)."""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{' '.join(cmd)} falló: {proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc.stdout


# (org.aulasmentor.controlcenter.elevar, auth_admin_keep) recuerda la
# contraseña durante la sesión; pkexec systemctl directo no está cubierto
# por esa regla (por eso pedía contraseña cada vez y a veces fallaba).
AYUDANTE = "/usr/lib/control-center/cc-priv"


def elevar(guion: str) -> None:
    """Ejecuta un guion como root por la pasarela polkit propia;
    si el módulo corre suelto (sin paquete), pkexec genérico."""
    if os.path.exists(AYUDANTE):
        subprocess.run(["pkexec", AYUDANTE, guion], check=True)
    else:
        subprocess.run(["pkexec", guion], check=True)


def sudo_exec(ordenes: list[str]) -> None:
    """Aplica las órdenes como root en UN guion que pasa por la pasarela
    (antes: pkexec systemctl …, acción polkit distinta cada vez)."""
    with tempfile.TemporaryDirectory(prefix="cc-serv-") as tmp:
        guion = Path(tmp) / "operar.sh"
        guion.write_text("#!/bin/sh\nset -e\n" + "\n".join(ordenes) + "\n",
                         encoding="utf-8")
        guion.chmod(0o755)
        elevar(str(guion))


def list_services() -> list[dict]:
    """Equivalente a ServiceTool::getServicesWithSystemctl."""
    if not shutil.which("systemctl"):
        sys.exit("systemctl no está disponible en esta máquina.")

    out = run([
        "systemctl", "list-unit-files", "-t", "service",
        "-a", "--state=enabled,disabled",
    ])
    services = []
    # e.g. "apache2.service      enabled"
    for line in out.splitlines():
        if ".service" not in line or "@" in line:
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("enabled", "disabled"):
            unit = parts[0]
            services.append({
                "name": unit.removesuffix(".service"),
                "unit": unit,
                "enabled": parts[1] == "enabled",
                "active": is_active(unit),
            })
    return services


def get_description(unit: str) -> str:
    """Equivalente a ServiceTool::getServiceDescription."""
    try:
        out = run(["systemctl", "cat", unit])
        for line in out.splitlines():
            if line.startswith("Description="):
                return line.split("=", 1)[1]
    except RuntimeError:
        pass
    return "Unknown"


def is_active(unit: str) -> bool:
    """Equivalente a ServiceTool::serviceIsActive."""
    try:
        return run(["systemctl", "is-active", unit]).strip() == "active"
    except RuntimeError:
        return False


def is_enabled(unit: str) -> bool:
    """Equivalente a ServiceTool::serviceIsEnabled."""
    try:
        return run(["systemctl", "is-enabled", unit]).strip() == "enabled"
    except RuntimeError:
        return False


def enable(unit: str, status: bool) -> bool:
    """Equivalente a ServiceTool::changeServiceStatus (enable/disable)."""
    return enable_many([unit], status)


def start(unit: str, status: bool) -> bool:
    """Equivalente a ServiceTool::changeServiceActive (start/stop)."""
    return start_many([unit], status)


def enable_many(units: list[str], status: bool) -> bool:
    """Habilita/inhabilita VARIOS servicios en UNA sola elevación."""
    try:
        sudo_exec(
            [f"systemctl {'enable' if status else 'disable'} "
             f"{shlex.quote(u)}" for u in units])
        return True
    except subprocess.CalledProcessError:
        return False


def start_many(units: list[str], status: bool) -> bool:
    """Arranca/detiene VARIOS servicios en UNA sola elevación."""
    try:
        sudo_exec(
            [f"systemctl {'start' if status else 'stop'} "
             f"{shlex.quote(u)}" for u in units])
        return True
    except subprocess.CalledProcessError:
        return False


def print_table(services: list[dict]) -> None:
    print(f"{'SERVICIO':<32} {'ACTIVADO':<10} {'EN Ejecución':<13} DESCRIPCIÓN")
    print("-" * 100)
    for s in services:
        act = "✅ activo" if s["active"] else "— parado"
        ena = "habilitado" if s["enabled"] else "inhabilitado"
        desc = get_description(s["unit"])[:50]
        print(f"{s['name']:<32} {ena:<10} {act:<13} {desc}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gestión de servicios systemd estilo Stacer."
    )
    parser.add_argument("servicio", nargs="?", help="nombre del servicio (sin .service)")
    parser.add_argument("--accion", choices=["enable", "disable", "start", "stop"],
                        help="acción a realizar sobre el servicio indicado")
    args = parser.parse_args()

    if args.accion:
        if not args.servicio:
            parser.error("--accion necesita el nombre de un servicio.")
        unit = args.servicio
        ok = {
            "enable": lambda: enable(unit, True),
            "disable": lambda: enable(unit, False),
            "start": lambda: start(unit, True),
            "stop": lambda: start(unit, False),
        }[args.accion]()
        print(f"✔ {args.accion} {unit} correcto." if ok
              else f"✖ Falló {args.accion} {unit}.")
        return

    if args.servicio:
        unit = args.servicio if args.servicio.endswith(".service") \
            else args.servicio + ".service"
        print(f"Servicio:   {unit}")
        print(f"Descripción: {get_description(unit)}")
        print(f"Activo:     {'sí' if is_active(unit) else 'no'}")
        print(f"Habilitado: {'sí' if is_enabled(unit) else 'no'}")
        return

    print_table(list_services())


if __name__ == "__main__":
    main()
