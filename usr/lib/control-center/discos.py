
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestor de dispositivos de bloque y puntos de montaje.

Lista los discos y particiones con su punto de montaje, sistema de
ficheros, espacio usado/libre y detecta unidades extraíbles (USB) para
poder expulsarlas de forma segura.

Uso:
  python3 discos.py                  -> tabla de dispositivos
  python3 discos.py --expulsar sdb1  -> expulsa la unidad (umount + power-off)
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
from dataclasses import dataclass
from pathlib import Path

AYUDANTE = "/usr/lib/control-center/cc-priv"


def elevar(guion: str) -> None:
    if os.path.exists(AYUDANTE):
        subprocess.run(["pkexec", AYUDANTE, guion], check=True)
    else:
        subprocess.run(["pkexec", guion], check=True)


def sudo_exec(ordenes: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="cc-disc-") as tmp:
        guion = Path(tmp) / "operar.sh"
        guion.write_text("#!/bin/sh\nset -e\n" + "\n".join(ordenes) + "\n",
                         encoding="utf-8")
        guion.chmod(0o755)
        elevar(str(guion))


def format_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{n} B"


@dataclass
class Disco:
    nombre: str            # sda1, nvme0n1p2…
    tipo: str              # disk | part | rom | loop
    punto_montaje: str     # /, /boot, /media/user/USB…  (vacío si no montado)
    fstype: str            # ext4, vfat, ntfs, swap…
    tamano: int            # bytes (0 si desconocido)
    usado: int             # bytes
    libre: int             # bytes
    porcentaje: float       # 0-100
    extraible: bool        # True si es unidad USB/extraíble
    trim_soportado: bool   # True si el dispositivo soporta TRIM (SSD)
    modelo: str            # modelo del disco (lsblk MODEL)

    @property
    def montado(self) -> bool:
        return bool(self.punto_montaje)

    @property
    def expulsable(self) -> bool:
        return self.extraible and self.montado

    @property
    def trimeable(self) -> bool:
        return self.trim_soportado and self.montado


def get_discos() -> list[Disco]:
    """Lista los dispositivos de bloque con lsblk (fuente primaria) y
    psutil como respaldo para uso/libre. Combina ambas fuentes."""
    discos: list[Disco] = []

    # Mapa de uso por punto de montaje desde psutil
    uso: dict[str, tuple[int, int, int, float]] = {}
    try:
        import psutil
        for p in psutil.disk_partitions(all=True):
            try:
                u = psutil.disk_usage(p.mountpoint)
                uso[p.mountpoint] = (u.total, u.used, u.free, u.percent)
            except (OSError, PermissionError):
                pass
    except ImportError:
        pass

    # lsblk: NAME TYPE FSTYPE SIZE MOUNTPOINT RM MODEL
    # -D añade DISC-GRAN DISC-MAX (TRIM): >0 bytes => soporta TRIM
    if shutil.which("lsblk"):
        try:
            out = subprocess.run(
                ["lsblk", "-b", "-D", "-o",
                 "NAME,TYPE,FSTYPE,SIZE,MOUNTPOINT,RM,MODEL,DISC-GRAN,DISC-MAX",
                 "-n", "-e", "7"],
                capture_output=True, text=True, timeout=30,
            ).stdout
        except (subprocess.TimeoutExpired, FileNotFoundError):
            out = ""
        for linea in out.splitlines():
            partes = linea.split(None, 8)
            if len(partes) < 5:
                continue
            nombre, tipo, fstype, tamano_str, mountpoint = partes[:5]
            rm = partes[5] if len(partes) > 5 else "0"
            modelo = partes[6].strip() if len(partes) > 6 else ""
            disc_gran = partes[7] if len(partes) > 7 else "0B"
            disc_max = partes[8].strip() if len(partes) > 8 else "0B"
            try:
                tamano = int(tamano_str)
            except ValueError:
                tamano = 0
            extraible = rm == "1" and tipo in ("disk", "part")
            trim = False
            for v in (disc_gran, disc_max):
                m = re.match(r"(\d+)", v)
                if m and int(m.group(1)) > 0:
                    trim = True
                    break
            usado = libre = 0
            porcentaje = 0.0
            if mountpoint and mountpoint in uso:
                _t, usado, libre, porcentaje = uso[mountpoint]
                tamano = tamano or _t
            elif fstype == "swap":
                porcentaje = 0.0
            discos.append(Disco(
                nombre=nombre, tipo=tipo,
                punto_montaje=mountpoint if mountpoint != "[SWAP]" else "",
                fstype=fstype or "—", tamano=tamano,
                usado=usado, libre=libre, porcentaje=porcentaje,
                extraible=extraible, trim_soportado=trim, modelo=modelo,
            ))
        if discos:
            return discos

    # Respaldo: solo psutil
    try:
        import psutil
        for p in psutil.disk_partitions(all=True):
            u = psutil.disk_usage(p.mountpoint)
            discos.append(Disco(
                nombre=p.device, tipo="part",
                punto_montaje=p.mountpoint, fstype=p.fstype,
                tamano=u.total, usado=u.used, libre=u.free,
                porcentaje=u.percent, extraible=False, trim_soportado=False,
                modelo="",
            ))
    except ImportError:
        pass
    return discos


def expulsar(disco: Disco) -> bool:
    """Expulsa una unidad extraíble: desmonta sus particiones montadas y
    apaga el dispositivo (udisksctl power-off). Devuelve True si tuvo éxito."""
    if not disco.expulsable:
        return False
    # Recolectar todas las particiones de este disco que estén montadas
    nombre_base = re.sub(r"p?\d+$", "", disco.nombre)  # sdb1 -> sdb, nvme0n1p2 -> nvme0n1
    ordenes: list[str] = []
    for d in get_discos():
        if d.nombre.startswith(nombre_base) and d.montado:
            ordenes.append(f"umount {shlex.quote(d.punto_montaje)} 2>/dev/null || true")
    # Apagar el dispositivo con udisksctl si está disponible
    if shutil.which("udisksctl"):
        ordenes.append(f"udisksctl power-off -b /dev/{shlex.quote(nombre_base)} 2>/dev/null || true")
    else:
        ordenes.append(f"eject /dev/{shlex.quote(nombre_base)} 2>/dev/null || true")
    try:
        sudo_exec(ordenes)
        return True
    except subprocess.CalledProcessError:
        return False


def _parse_trim_bytes(salida: str) -> int:
    """Extrae los bytes trimmeados de la salida de 'fstrim -v':
    '/: 123.4 GiB (132458790912 bytes) trimmed' -> 132458790912."""
    m = re.search(r"\((\d+)\s*bytes?\)\s*trimmed", salida)
    if m:
        return int(m.group(1))
    # Algunas traducciones: «recortados», «trimmed», «descartados»
    m = re.search(r"([\d.,]+)\s*([KMGT]?)i?B?\s+\S*\s*(?:trimmed|recortad)", salida)
    if m:
        num = float(m.group(1).replace(",", "."))
        mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[m.group(2)]
        return int(num * mult)
    return 0


def hacer_trim(disco: Disco) -> tuple[bool, str, int]:
    """Ejecuta 'fstrim -v' sobre el punto de montaje del disco (pkexec).
    Devuelve (ok, mensaje, bytes_trimmeados)."""
    if not disco.trimeable:
        return False, "el dispositivo no soporta TRIM o no está montado", 0
    if not shutil.which("fstrim"):
        return False, "fstrim no está instalado (instala util-linux)", 0
    try:
        with tempfile.TemporaryDirectory(prefix="cc-trim-") as tmp:
            guion = Path(tmp) / "trim.sh"
            guion.write_text(
                "#!/bin/sh\nset -e\n"
                f"fstrim -v {shlex.quote(disco.punto_montaje)}\n",
                encoding="utf-8")
            guion.chmod(0o755)
            if os.path.exists(AYUDANTE):
                cmd = ["pkexec", AYUDANTE, str(guion)]
            else:
                cmd = ["pkexec", str(guion)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0:
                salida = r.stdout.strip()
                bytes_trim = _parse_trim_bytes(salida)
                return True, salida or "TRIM completado", bytes_trim
            return False, (r.stderr or r.stdout).strip()[-300:], 0
    except subprocess.CalledProcessError as e:
        return False, str(e), 0
    except subprocess.TimeoutExpired:
        return False, "fstrim tardó más de 120 s (disco muy lleno?)", 0


def print_table(discos: list[Disco]) -> None:
    print(f"{'DISPOSITIVO':<14} {'MONTAJE':<28} {'FS':<8} {'TAMAÑO':>10} {'USADO':>10} {'%':>5}  TIPO")
    print("-" * 100)
    for d in discos:
        montaje = d.punto_montaje or "—"
        partes_tipo = []
        if d.extraible:
            partes_tipo.append("🔌 USB")
        else:
            partes_tipo.append(d.tipo)
        if d.trim_soportado:
            partes_tipo.append("✂ TRIM")
        tipo = " ".join(partes_tipo)
        modelo = f"  ({d.modelo})" if d.modelo else ""
        print(f"{d.nombre:<14} {montaje:<28} {d.fstype:<8} "
              f"{format_bytes(d.tamano):>10} {format_bytes(d.usado):>10} "
              f"{d.porcentaje:>4.0f}%  {tipo}{modelo}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Dispositivos de bloque y puntos de montaje."
    )
    parser.add_argument("--expulsar", metavar="DISPOSITIVO",
                        help="expulsa la unidad extraíble indicada (p. ej. sdb)")
    parser.add_argument("--trim", metavar="DISPOSITIVO",
                        help="ejecuta fstrim en el punto de montaje del "
                             "dispositivo indicado (p. ej. sda2 o /)")
    args = parser.parse_args()

    discos = get_discos()
    if args.trim:
        objetivo = next((d for d in discos
                         if d.nombre == args.trim
                         or d.punto_montaje == args.trim), None)
        if objetivo is None:
            sys.exit(f"✖ No se encontró el dispositivo o montaje «{args.trim}».")
        ok, salida, bytes_trim = hacer_trim(objetivo)
        if ok:
            trim_txt = f" ({format_bytes(bytes_trim)} trimmeados)" if bytes_trim else ""
            print(f"✔ TRIM en {objetivo.punto_montaje}: {salida}{trim_txt}")
        else:
            print(f"✖ TRIM falló en {objetivo.punto_montaje}: {salida}")
        return
    if args.expulsar:
        nombre = args.expulsar.lstrip("/dev/")
        objetivo = next((d for d in discos
                         if d.nombre == nombre
                         or re.sub(r"p?\d+$", "", d.nombre) == nombre), None)
        if objetivo is None:
            sys.exit(f"✖ No se encontró el dispositivo «{nombre}».")
        if not objetivo.extraible:
            sys.exit(f"✖ «{nombre}» no es una unidad extraíble.")
        ok = expulsar(objetivo)
        print(f"✔ «{nombre}» expulsado." if ok
              else f"✖ No se pudo expulsar «{nombre}» (¿en uso?).")
        return

    print_table(discos)


if __name__ == "__main__":
    main()
