

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Desinstalador de paquetes (inspirado en UninstallerPage / PackageTool de Stacer)

Detecta el gestor de paquetes (apt-get, dnf, yum, pacman, zypper) y también
snap. Lista, filtra y desinstala paquetes.

Uso:
  python3 desinstalador.py                    -> lista los paquetes del sistema
  python3 desinstalador.py --snap             -> lista los paquetes snap
  python3 desinstalador.py filtro             -> filtra por nombre (contiene)
  python3 desinstalador.py --desinstalar pkg  -> desinstala (con pkexec, como Stacer)
  python3 desinstalador.py --desinstalar-snap pkg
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


def which(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.stdout


# Pasarela polkit del paquete (regla org.aulasmentor.controlcenter.elevar,
# auth_admin_keep): pkexec DIRECTO sobre otra orden -p. ej.
# 'pkexec apt-get'- no está cubierto por esa regla y falla según
# el agente; TODAS las elevaciones van por guion temporal.
AYUDANTE = "/usr/lib/control-center/cc-priv"


def sudo_exec(cmd: list[str]) -> bool:
    """Ejecuta una orden como root: directo si ya lo somos, si no con
    UN guion temporal elevado por la pasarela polkit propia (o
    pkexec genérico si el módulo corre suelto, sin el paquete)."""
    try:
        if os.geteuid() == 0:
            subprocess.run(cmd, check=True)
            return True
        with tempfile.TemporaryDirectory(prefix="cc-des-") as tmp:
            guion = Path(tmp) / "operar.sh"
            guion.write_text(
                "#!/bin/sh\nset -e\n"
                + " ".join(shlex.quote(c) for c in cmd) + "\n",
                encoding="utf-8")
            guion.chmod(0o755)
            if os.path.exists(AYUDANTE):
                subprocess.run(["pkexec", AYUDANTE, str(guion)], check=True)
            else:
                subprocess.run(["pkexec", str(guion)], check=True)
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------ detectar gestor (PackageTool)


def current_package_tool() -> str | None:
    """Replica la detección estática de PackageTool::currentPackageTool."""
    for tool in ("apt-get", "dnf", "yum", "pacman", "zypper"):
        if which(tool):
            return tool
    return None


# -------------------------------------------------------------- listar paquetes


def get_dpkg_packages() -> list[str]:
    """Equivalente a PackageTool::getDpkgPackages.
    Si 'dpkg --get-selections' no devuelve nada, usa el mismo criterio
    leyendo /var/lib/dpkg/status directamente."""
    out = run(["bash", "-c", "dpkg --get-selections 2> /dev/null"])
    # Igual que Stacer: solo líneas que terminan en " install"
    packages = [
        line.split()[0]
        for line in out.splitlines()
        if re.search(r"\s+install$", line) and line.split()
    ]
    if packages:
        return packages

    # plan B: parsear la base de datos de dpkg
    status = Path("/var/lib/dpkg/status")
    if not status.is_file():
        return []
    result, current = [], None
    for line in status.read_text(errors="replace").splitlines():
        if line.startswith("Package:"):
            current = line.split(":", 1)[1].strip()
        elif line.startswith("Status:") and current:
            if "install ok installed" in line:
                result.append(current)
    return result


def get_rpm_packages() -> list[str]:
    """Equivalente a PackageTool::getRpmPackages."""
    return [l for l in run(["bash", "-c", "rpm -qa 2> /dev/null"]).splitlines() if l.strip()]


def get_pacman_packages() -> list[str]:
    """Equivalente a PackageTool::getPacmanPackages."""
    out = run(["bash", "-c", "pacman -Q 2> /dev/null"])
    return [line.split()[0] for line in out.splitlines() if line.strip()]


def get_packages() -> list[str]:
    """Equivalente a ToolManager::getPackages."""
    tool = current_package_tool()
    if tool in ("apt-get", "apt"):
        return get_dpkg_packages()
    if tool in ("dnf", "yum", "zypper"):
        return get_rpm_packages()
    if tool == "pacman":
        return get_pacman_packages()
    return []


def get_snap_packages() -> list[str]:
    """Equivalente a PackageTool::getSnapPackages."""
    if not which("snap"):
        return []
    out = run(["snap", "list"]).splitlines()
    return [line.split()[0] for line in out[1:] if line.strip()]


# ------------------------------------------------------------ desinstalar


def uninstall_packages(packages: list[str]) -> bool:
    """Equivalente a ToolManager::uninstallPackages."""
    tool = current_package_tool()
    if tool in ("apt-get", "apt"):
        return sudo_exec(["apt-get", "remove", "-y", *packages])
    if tool == "dnf":
        return sudo_exec(["dnf", "remove", "-y", *packages])
    if tool == "yum":
        return sudo_exec(["yum", "remove", "-y", *packages])
    if tool == "pacman":
        return sudo_exec(["pacman", "-R", "--noconfirm", *packages])
    if tool == "zypper":
        return sudo_exec(["zypper", "remove", "-y", *packages])
    return False


def uninstall_snap_packages(packages: list[str]) -> bool:
    """Equivalente a PackageTool::snapRemovePackages."""
    if not which("snap"):
        return False
    return sudo_exec(["snap", "remove", *packages])


# ------------------------------------------------------- buscar / instalar

def search_packages(texto: str, limite: int = 100) -> list[tuple[str, str, bool]]:
    """Busca paquetes APT en los repositorios configurados con
    «apt-cache search» (NO necesita permisos). Devuelve tripletas
    (nombre, descripción, ya_instalado), como máximo «limite»."""
    texto = texto.strip()
    if not texto or not which("apt-cache"):
        return []
    instalados = {p.split()[0] for p in get_packages()}
    pares: list[tuple[str, str, bool]] = []
    for linea in run(["apt-cache", "search", texto]).splitlines():
        if " - " not in linea:
            continue
        nombre, desc = linea.split(" - ", 1)
        nombre = nombre.strip()
        if not nombre:
            continue
        pares.append((nombre, desc.strip(), nombre in instalados))
        if len(pares) >= limite:
            break
    return pares


def install_packages(packages: list[str]) -> bool:
    """Equivalente a ToolManager::installPackages: instala con el gestor
    detectado (apt-get install -y …), en UNA sola elevación pkexec."""
    tool = current_package_tool()
    if tool in ("apt-get", "apt"):
        return sudo_exec(["apt-get", "install", "-y", *packages])
    if tool in ("dnf", "yum"):
        return sudo_exec([tool, "install", "-y", *packages])
    if tool == "pacman":
        return sudo_exec(["pacman", "-S", "--noconfirm", *packages])
    if tool == "zypper":
        return sudo_exec(["zypper", "install", "-y", *packages])
    return False


def _parse_apt_list(salida: str) -> list[tuple[str, str, str]]:
    """Tripletas desde la salida de 'apt list --upgradable'. La frase
    final que separa versión nueva de instalada CAMBIA con cada
    traducción de apt («upgradable desde:», «se puede actualizar
    desde:», «actualizable desde:», «upgradable from:»…); lo estable
    es que la línea termina con 'desde:' o 'from:' justo antes de la
    versión VIEJA. Así se descubrió el fallo de 1.25/1.26 en el
    escritorio de Esteban: su Ubuntu 24.04 en español dice
    «[se puede actualizar desde: 1:128.0]» y la expresión regular
    original solo entendía «upgradable desde:»."""
    trios: list[tuple[str, str, str]] = []
    for linea in salida.splitlines():
        if not linea or linea.startswith(("Listing", "Listando",
                                          "AVISO", "W:", "E:", "N:")):
            continue
        m = re.match(r"([^/\s]+)/\S+\s+(\S+)", linea)
        if not m:
            continue
        vieja = None
        for marca in ("desde:", "from:"):
            i = linea.rfind(marca)
            if i >= 0:
                cola = (linea[i + len(marca):]
                        .strip().rstrip("]").strip().rstrip("."))
                if cola:
                    vieja = cola
                    break
        if vieja:
            trios.append((m.group(1), m.group(2), vieja))
    return trios


def _parse_simulate(salida: str) -> list[tuple[str, str, str]]:
    """PLAN B a prueba de traducciones: 'apt-get --simulate upgrade'
    lista las instalaciones previstas con palabras fijas SIN traducir
    ('Inst vim (2:9.1.0016-1ubuntu7.10 noble [amd64])
    [2:9.1.0016-1ubuntu7.9]'): la versión NUEVA va entre paréntesis y
    la VIEJA es el ÚLTIMO grupo entre corchetes de la línea."""
    trios: list[tuple[str, str, str]] = []
    for linea in salida.splitlines():
        if not linea.startswith("Inst "):
            continue
        partes = linea.split()
        nueva = re.search(r"\((\S+)", linea)
        corchetes = re.findall(r"\[([^\]]+)\]", linea)
        if len(partes) >= 2 and nueva:
            trios.append(
                (partes[1], nueva.group(1),
                 corchetes[-1] if corchetes else ""))
    return trios


def get_upgradable() -> list[tuple[str, str, str]]:
    """Paquetes instalados con versión más nueva disponible (SIN
    permisos). Primero se lee 'apt list --upgradable' entendiendo
    todas las traducciones conocidas; si su texto no casa con
    ninguna, el plan B es 'apt-get --simulate upgrade' (palabras
    fijas en inglés, nunca traducidas). Si no hay apt, lista
    vacía: sin prometer de más."""
    if not which("apt"):
        return []
    trios = _parse_apt_list(run(["apt", "list", "--upgradable"]))
    if trios:
        return trios
    if which("apt-get"):
        return _parse_simulate(run(["apt-get", "--simulate", "upgrade"]))
    return []


def upgrade_packages(progreso=None) -> bool:
    """'apt-get --yes upgrade' como root, por la pasarela polkit (UNA
    sola elevación), igual que apt_update en repositorios.py: la
    salida de apt se reenvía al stdout del proceso elevado, así que
    'progreso' recibe en vivo cada línea («Obj:», «Des:», «Config:»…)
    para pintarla en la GUI. True si apt terminó bien."""
    with tempfile.TemporaryDirectory(prefix="cc-des-") as tmp:
        guion = Path(tmp) / "mejorar.sh"
        guion.write_text("#!/bin/sh\nexec apt-get --yes upgrade\n",
                         encoding="utf-8")
        guion.chmod(0o755)
        if os.geteuid() == 0:            # ya somos root: sin pkexec
            cmd = [str(guion)]
        elif os.path.exists(AYUDANTE):
            cmd = ["pkexec", AYUDANTE, str(guion)]
        else:
            cmd = ["pkexec", str(guion)]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        assert proc.stdout is not None
        for linea in proc.stdout:
            if progreso:
                progreso(linea.rstrip("\n"))
        return proc.wait() == 0


# ------------------------------------------------- tienda snap (instalar)


def search_snaps(texto: str, limite: int = 100) -> list[tuple[str, str, bool]]:
    """Busca en la tienda Snap con «snap find» (sin permisos).
    Devuelve tripletas (nombre, resumen, ya_instalado)."""
    texto = texto.strip()
    if not texto or not which("snap"):
        return []
    try:
        salida = subprocess.run(["snap", "find", texto],
                                capture_output=True, text=True,
                                timeout=60).stdout
    except Exception:  # noqa: BLE001
        return []
    lineas = [l for l in salida.splitlines() if l.strip()]
    if len(lineas) < 2:
        return []                        # sin cabecera no hay nada fiable
    pos_sum = lineas[0].find("Summary")
    instalados = {p.split()[0] for p in get_snap_packages()}
    pares: list[tuple[str, str, bool]] = []
    for l in lineas[1:]:
        partes = l.split()
        if not partes:
            continue
        nombre = partes[0]
        resumen = l[pos_sum:].strip() if (pos_sum >= 0
                                          and len(l) > pos_sum) else ""
        pares.append((nombre, resumen, nombre in instalados))
        if len(pares) >= limite:
            break
    return pares


def install_snaps(paquetes: list[str]) -> bool:
    """Instala uno o más snaps («snap install …») en UNA sola
    elevación por la pasarela polkit."""
    paquetes = [p.strip() for p in paquetes if p.strip()]
    if not paquetes or not which("snap"):
        return False
    return sudo_exec(["snap", "install", *paquetes])


# ---------------------------------------------------------------- appimages


def get_appimages() -> list[str]:
    """Busca ficheros AppImage en las ubicaciones típicas (directorio
    a directorio, sin recorrer árboles completos)."""
    home = Path.home()
    directorios = [
        home / "Applications", home / "AppImages", home / ".local/bin",
        home / "bin", home / ".apps", home / "Descargas",
        home / "Downloads", Path("/opt"), Path("/usr/local/bin"),
    ]
    encontrados = []
    for d in directorios:
        if not d.is_dir():
            continue
        try:
            hijos = list(d.iterdir())
        except OSError:
            continue
        for p in hijos:
            if p.is_file() and p.suffix.lower() == ".appimage":
                encontrados.append(str(p))
    return sorted(set(encontrados))


def install_appimage(ruta: str) -> tuple[bool, str]:
    """Instala un fichero AppImage para el usuario actual: lo copia a
    ~/Applications (se crea si no existe), le da permisos de
    ejecución y crea su entrada de menú (.desktop). NO necesita
    permisos de administrador. Devuelve (ok, destino o motivo)."""
    src = Path(str(ruta).strip()).expanduser()
    if src.suffix.lower() != ".appimage":
        return False, f"no es un fichero .AppImage: {src}"
    if not src.is_file():
        return False, f"no existe: {src}"
    destino_dir = Path.home() / "Applications"
    try:
        destino_dir.mkdir(parents=True, exist_ok=True)
        dst = destino_dir / src.name
        shutil.copy2(src, dst)
        dst.chmod(dst.stat().st_mode | 0o111)   # +x
    except OSError as e:  # noqa: BLE001
        return False, f"copiando a {destino_dir}: {e}"
    desk = (Path.home() / ".local/share/applications"
            / f"{dst.stem}.desktop")
    try:
        desk.parent.mkdir(parents=True, exist_ok=True)
        desk.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={dst.stem.replace('-', ' ').replace('_', ' ').strip()}\n"
            f"Exec={dst}\n"
            "Icon=application-x-executable\n"
            "Terminal=false\n"
            "Categories=Utility;\n",
            encoding="utf-8")
    except OSError as e:  # noqa: BLE001
        return False, f"creando el menú: {e}"
    return True, str(dst)


def remove_appimage(ruta: str) -> bool:
    """Elimina un fichero AppImage y las entradas de menú (.desktop)
    que lo referencien. Recurre a pkexec si no se puede borrar a mano."""
    ruta = str(ruta).strip()
    if not ruta.lower().endswith(".appimage"):
        return False
    p = Path(ruta)
    if not p.is_file():
        return False
    try:
        p.unlink()
        ok = True
    except OSError:
        ok = sudo_exec(["rm", "--", str(p)])
    # entradas .desktop del usuario que apunten al mismo fichero
    for desk in (Path.home() / ".local/share/applications").glob("*.desktop"):
        try:
            if str(p) in desk.read_text(errors="replace"):
                desk.unlink()
        except OSError:
            pass
    return ok


# ----------------------------------------------------------------- CLI


def print_list(packages: list[str], kind: str) -> None:
    print(f"{kind} ({len(packages)})")
    print("-" * 60)
    for i in range(0, len(packages), 4):
        row = [p[:24] for p in packages[i:i + 4]]
        print("  ".join(f"{p:<26}" for p in row))
    if not packages:
        print("(no hay paquetes instalados con ese filtro)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Desinstalador de paquetes estilo Stacer (reescritura en Python)."
    )
    parser.add_argument("filtro", nargs="?", help="filtrar por nombre (contiene)")
    parser.add_argument("--snap", action="store_true", help="listar paquetes snap")
    parser.add_argument("--desinstalar", metavar="PAQUETE[,PAQUETE2...]",
                        help="desinstalar paquetes del sistema")
    parser.add_argument("--buscar", metavar="TEXTO",
                        help="busca paquetes apt por instalar (apt-cache search)")
    parser.add_argument("--instalar", metavar="PAQUETE[,PAQUETE2...]",
                        help="instala paquetes del sistema")
    parser.add_argument("--desinstalar-snap", metavar="PAQUETE",
                        help="desinstalar un paquete snap")
    parser.add_argument("--buscar-snap", metavar="TEXTO",
                        help="busca en la tienda Snap por instalar (snap find)")
    parser.add_argument("--instalar-snap", metavar="PAQ[,PAQ2...]",
                        help="instala paquetes snap (snap install)")
    parser.add_argument("--instalar-appimage", metavar="FICHERO[,FICHERO2...]",
                        help="instala AppImage(s) en ~/Applications con menú")
    parser.add_argument("--mejorables", action="store_true",
                        help="lista los paquetes con versión nueva "
                             "disponible (apt list --upgradable)")
    parser.add_argument("--mejorar", action="store_true",
                        help="actualiza TODOS los paquetes actualizables "
                             "('apt-get upgrade', pide permisos)")
    args = parser.parse_args()

    if args.buscar is not None:
        for nombre, desc, inst in search_packages(args.buscar):
            print(f"{nombre}{' [ya instalado]' if inst else ''} - {desc}")
        return

    if args.instalar:
        pkgs = [p.strip() for p in args.instalar.split(",") if p.strip()]
        if install_packages(pkgs):
            print(f"✔ Instalados: {', '.join(pkgs)}")
        else:
            print(f"✖ Falló la instalación de: {', '.join(pkgs)}")
        return

    if args.desinstalar:
        pkgs = [p.strip() for p in args.desinstalar.split(",") if p.strip()]
        if uninstall_packages(pkgs):
            print(f"✔ Desinstalados: {', '.join(pkgs)}")
        else:
            print(f"✖ Falló la desinstalación de: {', '.join(pkgs)}")
        return

    if args.desinstalar_snap:
        if uninstall_snap_packages([args.desinstalar_snap]):
            print(f"✔ Snap desinstalado: {args.desinstalar_snap}")
        else:
            print(f"✖ Falló la desinstalación de {args.desinstalar_snap}")
        return

    if args.buscar_snap is not None:
        for nombre, desc, inst in search_snaps(args.buscar_snap):
            print(f"{nombre}{' [ya instalado]' if inst else ''} - {desc}")
        return

    if args.instalar_snap:
        pkgs = [p.strip() for p in args.instalar_snap.split(",") if p.strip()]
        if install_snaps(pkgs):
            print(f"✔ Snaps instalados: {', '.join(pkgs)}")
        else:
            print(f"✖ Falló la instalación de: {', '.join(pkgs)}")
        return

    if args.instalar_appimage:
        ficheros = [f.strip() for f in args.instalar_appimage.split(",")
                    if f.strip()]
        for f in ficheros:
            ok, msg = install_appimage(f)
            if ok:
                print(f"✔ AppImage instalado: {msg}")
            else:
                print(f"✖ {msg}")
        return

    if args.mejorables:
        trios = get_upgradable()
        if not trios:
            print("✔ Sin paquetes actualizables (o sin apt en el sistema).")
            return
        print(f"{len(trios)} paquete(s) actualizable(s):")
        for nombre, nueva, vieja in trios:
            print(f"  {nombre}  {vieja} → {nueva}")
        print("(con --mejorar se actualizan todos; pide permisos)")
        return

    if args.mejorar:
        trios = get_upgradable()
        if not trios:
            print("✔ Nada que actualizar.")
            return
        print(f"Actualizando {len(trios)} paquete(s) con "
              "'apt-get upgrade' (pide la contraseña)…")
        sys.exit(0 if upgrade_packages() else 1)

    if args.snap:
        pkgs = get_snap_packages()
    else:
        pkgs = get_packages()

    if args.filtro:
        needle = args.filtro.lower()
        pkgs = [p for p in pkgs if needle in p.lower()]

    kind = "Paquetes snap" if args.snap else \
        f"Paquetes ({current_package_tool() or 'sin gestor detectado'})"
    print_list(pkgs, kind)


if __name__ == "__main__":
    main()
