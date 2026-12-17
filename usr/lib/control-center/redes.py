
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestor de configuración de red: /etc/hosts y DNS (/etc/resolv.conf)

Lista, añade, edita, comenta y elimina entradas de /etc/hosts; muestra y
sustituye los servidores DNS de /etc/resolv.conf (avisando cuando el
fichero es un enlace gestionado por systemd-resolved).

Uso:
  python3 redes.py hosts                     -> tabla de /etc/hosts
  python3 redes.py dns                       -> servidores DNS y avisos
  python3 redes.py add-host 1.2.3.4 nombre [nombre2 …] [--nota "…"]
  python3 redes.py edit-host 1.2.3.4 nombre [nombre2 …] [--nota "…"]
  python3 redes.py del-host 1.2.3.4
  python3 redes.py off-host 1.2.3.4           -> comenta la línea
  python3 redes.py on-host 1.2.3.4            -> descomenta la línea
  python3 redes.py set-dns 1.1.1.1 8.8.8.8    -> reescribe los nameservers

Los cambios usan pkexec (como Stacer).
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HOSTS = Path("/etc/hosts")
RESOLV = Path("/etc/resolv.conf")
# Pasarela única de pkexec del paquete: su regla polkit
# (org.aulasmentor.controlcenter.elevar, auth_admin_keep) recuerda la
# contraseña durante la sesión, de modo que NO se pide una contraseña
# por cada operación (antes eran hasta tres seguidas por guardado).
AYUDANTE = "/usr/lib/control-center/cc-priv"


# ------------------------------------------------------------------ ficheros

def read_file(path: Path) -> list[str]:
    """Lee un fichero de texto plano. /etc/hosts y /etc/resolv.conf son
    legibles por todos; pkexec cat es el plan B."""
    try:
        return path.read_text(encoding="utf-8",
                              errors="surrogateescape").splitlines()
    except (PermissionError, FileNotFoundError):
        r = subprocess.run(["pkexec", "cat", str(path)],
                           capture_output=True, text=True, check=True)
        return r.stdout.splitlines()


def write_file(path: Path, lines: list[str]) -> None:
    """Escribe (o borra, si 'lines' está vacía) UN fichero completo con
    UNA sola elevación pkexec, minimizando los diálogos de contraseña.

    El fichero queda en 0644 (install ignora el umask del usuario) y
    se elimina antes de escribir para no seguir enlaces simbólicos
    (p. ej. resolv.conf apuntando a systemd-resolved)."""
    with tempfile.TemporaryDirectory(prefix="cc-red-") as tmp:
        ordenes = [f'rm -f {shlex.quote(str(path))}']
        if [l for l in lines if l.strip()]:
            fuente = Path(tmp) / "contenido"
            fuente.write_text("\n".join(lines) + "\n", encoding="utf-8")
            ordenes.append(f'install -m 0644 {shlex.quote(str(fuente))} {shlex.quote(str(path))}')
        guion = Path(tmp) / "aplicar.sh"
        guion.write_text("#!/bin/sh\nset -e\n" + "\n".join(ordenes) + "\n",
                         encoding="utf-8")
        if os.path.exists(AYUDANTE):
            subprocess.run(["pkexec", AYUDANTE, str(guion)], check=True)
        else:
            subprocess.run(["pkexec", str(guion)], check=True)


# --------------------------------------------------------------------- hosts

@dataclass
class EntradaHost:
    ip: str
    nombres: list[str]
    comentario: str | None = None
    linea: int = -1                     # índice de la línea en el fichero
    activa: bool = True


def ip_valida(ip: str) -> bool:
    try:
        ipaddress.ip_address(ip)
        return True
    except ValueError:
        return False


def parse_host_line(s: str):
    """'1.2.3.4 a b  # nota' -> (ip, [nombres], nota) o None si no es entrada."""
    main = s.split("#", 1)[0].strip()
    partes = main.split()
    if len(partes) < 2 or not ip_valida(partes[0]):
        return None
    nota = s.split("#", 1)[1].strip() if "#" in s else None
    return partes[0], partes[1:], nota


def get_hosts(path: Path = HOSTS) -> list[EntradaHost]:
    entradas: list[EntradaHost] = []
    for i, ln in enumerate(read_file(path)):
        s = ln.strip()
        if not s:
            continue
        activa = not s.startswith("#")
        p = parse_host_line(s.lstrip("#").strip())
        if p is None:
            continue                     # comentario puro u otra cosa
        entradas.append(EntradaHost(p[0], p[1], p[2], i, activa))
    return entradas


def _componer(e: EntradaHost) -> str:
    txt = f"{e.ip} {' '.join(e.nombres)}"
    if e.comentario:
        txt = f"{txt}  # {e.comentario}"
    return txt if e.activa else f"# {txt}"


def _reescribir(e: EntradaHost, nueva: EntradaHost | None,
                path: Path) -> None:
    lineas = read_file(path)
    if nueva is None:
        del lineas[e.linea]
    else:
        lineas[e.linea] = _componer(nueva)
    write_file(path, lineas)


def add_host(ip: str, nombres: list[str], comentario: str | None = None,
             path: Path = HOSTS) -> EntradaHost:
    if not ip_valida(ip):
        raise ValueError(f"IP no válida: {ip}")
    if not nombres:
        raise ValueError("Falta el nombre de host")
    e = EntradaHost(ip, list(nombres), comentario)
    lineas = read_file(path)
    e.linea = len(lineas)
    lineas.append(_componer(e))
    write_file(path, lineas)
    return e


def edit_host(e: EntradaHost, ip: str, nombres: list[str],
              comentario: str | None = None, path: Path = HOSTS) -> bool:
    if not ip_valida(ip):
        return False
    _reescribir(e, EntradaHost(ip, list(nombres), comentario,
                              e.linea, e.activa), path)
    return True


def remove_host(e: EntradaHost, path: Path = HOSTS) -> None:
    _reescribir(e, None, path)


def set_host_status(e: EntradaHost, activo: bool,
                    path: Path = HOSTS) -> None:
    _reescribir(e, EntradaHost(e.ip, e.nombres, e.comentario,
                               e.linea, activo), path)


def buscar(ip: str, entradas: list[EntradaHost]) -> EntradaHost | None:
    for e in entradas:
        if e.ip == ip:
            return e
    return None


# ---------------------------------------------------------------------- DNS

def get_dns(path: Path = RESOLV) -> list[str]:
    ns: list[str] = []
    for ln in read_file(path):
        s = ln.strip()
        partes = s.split()
        if partes and partes[0] == "nameserver" and len(partes) > 1:
            ns.append(partes[1])
    return ns


def resolv_gestionado(path: Path = RESOLV) -> str | None:
    """A dónde apunta resolv.conf si es un enlace (systemd-resolved…)."""
    try:
        if path.is_symlink():
            return str(path.resolve())
    except OSError:
        return "?"                        # sin permisos para leer el enlace
    return None


def set_dns(servidores: list[str], path: Path = RESOLV,
            forzar: bool = False) -> tuple[bool, str]:
    """Sustituye las líneas nameserver (conserva search/options…).

    Si resolv.conf es un enlace a systemd-resolved, se niega salvo
    forzar=True: quien escribe ahí asume que resolved dejará de mandar."""
    gestion = resolv_gestionado(path)
    if gestion and not forzar:
        return False, (f"{path} es un enlace a {gestion} "
                      "(systemd-resolved): no se toca salvo confirmación.")
    for s in servidores:
        if not ip_valida(s):
            return False, f"IP no válida: {s}"
    lineas = [ln for ln in read_file(path)
              if not ln.strip().split()[:1] == ["nameserver"]]
    lineas += [f"nameserver {s}" for s in servidores]
    write_file(path, lineas)
    return True, ""


# --------------------------------------------------------------------- consola

def print_hosts(path: Path = HOSTS) -> None:
    entradas = get_hosts(path)
    if not entradas:
        print(f"{path} no tiene entradas.")
        return
    print(f"{'ESTADO':<10} {'IP':<39} NOMBRES")
    for e in entradas:
        estado = "✔ activa" if e.activa else "✖ comentada"
        nota = f"   # {e.comentario}" if e.comentario else ""
        print(f"{estado:<10} {e.ip:<39} {' '.join(e.nombres)}{nota}")


def print_dns(path: Path = RESOLV) -> None:
    gestion = resolv_gestionado(path)
    print("Servidores DNS:", ", ".join(get_dns(path)) or "(ninguno)")
    if gestion:
        print(f"⚠ {path} es un enlace a {gestion}: lo gestiona "
              "systemd-resolved.")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="Gestión de red: /etc/hosts y DNS (/etc/resolv.conf)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hosts", help="listar /etc/hosts")
    sub.add_parser("dns", help="mostrar servidores DNS")
    p = sub.add_parser("add-host", help="añadir una entrada")
    p.add_argument("ip"); p.add_argument("nombres", nargs="+")
    p.add_argument("--nota", default=None)
    p = sub.add_parser("edit-host", help="editar la 1ª entrada con esa IP")
    p.add_argument("ip"); p.add_argument("nombres", nargs="+")
    p.add_argument("--nota", default=None)
    p = sub.add_parser("del-host", help="borrar la 1ª entrada con esa IP")
    p.add_argument("ip")
    p = sub.add_parser("off-host", help="comentar la 1ª entrada con esa IP")
    p.add_argument("ip")
    p = sub.add_parser("on-host", help="descomentar la 1ª entrada con esa IP")
    p.add_argument("ip")
    p = sub.add_parser("set-dns", help="sustituir los nameserver")
    p.add_argument("dns", nargs="+")

    a = ap.parse_args(argv)
    if a.cmd == "hosts":
        print_hosts()
    elif a.cmd == "dns":
        print_dns()
    elif a.cmd == "add-host":
        add_host(a.ip, a.nombres, a.nota)
        print(f"Añadido: {a.ip} {' '.join(a.nombres)}")
    elif a.cmd in ("edit-host", "del-host", "off-host", "on-host"):
        e = buscar(a.ip, get_hosts())
        if e is None:
            sys.exit(f"No hay ninguna entrada con la IP {a.ip}")
        if a.cmd == "edit-host":
            edit_host(e, a.ip, a.nombres, a.nota)
            print("Editado.")
        elif a.cmd == "del-host":
            remove_host(e)
            print("Eliminado.")
        else:
            set_host_status(e, a.cmd == "on-host")
            print("Hecho.")
    elif a.cmd == "set-dns":
        ok, err = set_dns(a.dns)
        if not ok:
            sys.exit(err)
        print("Servidores DNS actualizados.")


if __name__ == "__main__":
    main()
