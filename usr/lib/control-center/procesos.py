
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestor de procesos (inspirado en ProcessesPage / ProcessInfo de Stacer)

Uso:
  python3 procesos.py                        -> procesos del usuario actual
  python3 procesos.py --todos                -> procesos de todos los usuarios
  python3 procesos.py nginx                   -> filtra por nombre (regex, como Stacer)
  python3 procesos.py --orden memoria        -> ordena por %mem (por defecto: %cpu)
  python3 procesos.py --matar 1234           -> termina el proceso (kill)
  python3 procesos.py --matar 1234 --forzar  -> kill -9 (SIGKILL)

Al matar un proceso ajeno se usa pkexec, igual que Stacer.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Equivalente a ProcessInfo::updateProcesses (13 columnas, como Stacer)
PS_COLUMNS = [
    "pid", "rss", "pmem", "vsize", "uname:50", "pcpu", "start_time",
    "state", "group", "nice", "cputime", "session", "cmd",
]

# motivo del último fallo de muestreo (vacío si todo fue bien); útil
# para que una GUI pueda explicarse sola en vez de mostrar tabla vacía
ULTIMO_ERROR = ""


def format_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{n} B"


@dataclass
class Process:
    """Equivalente a la struct Process de Stacer."""
    pid: int
    rss: int         # bytes (ps lo da en KB; se multiplica, como el original)
    pmem: float      # % memoria
    vsize: int       # bytes
    uname: str
    pcpu: float      # % CPU
    start_time: str
    state: str
    group: str
    nice: int
    cputime: str
    session: str
    cmd: str


def get_processes() -> list[Process]:
    """Equivalente a ProcessInfo::updateProcesses.

    Usa psutil si está disponible (más fiable que parsear la salida de
    'ps', y ya es dependencia de la aplicación) y si no, recurre a
    'ps'. Nunca termina el programa: ante cualquier problema devuelve
    una lista vacía y deja el motivo en ULTIMO_ERROR.
    """
    global ULTIMO_ERROR
    ULTIMO_ERROR = ""
    procesos: list[Process] = []

    # --- fuente primaria: psutil ---
    try:
        import psutil  # noqa: PLC0415 (import perezoso opcional)
    except ImportError:
        psutil = None

    if psutil is not None:
        try:
            for pr in psutil.process_iter():
                try:
                    with pr.oneshot():
                        mem = pr.memory_info()
                        try:
                            nombre = pr.username()
                        except psutil.AccessDenied:
                            nombre = "?"
                        utime, stime = pr.cpu_times()[:2]
                        procesos.append(Process(
                            pid=pr.pid,
                            rss=mem.rss,
                            pmem=pr.memory_percent() or 0.0,
                            vsize=mem.vms,
                            uname=nombre,
                            pcpu=pr.cpu_percent(interval=None) or 0.0,
                            start_time=str(int(pr.create_time())),
                            state=pr.status(),
                            group="",
                            nice=int(pr.nice()),
                            cputime=f"{int(utime + stime)}",
                            session="0",
                            cmd=" ".join(pr.cmdline()) or pr.name(),
                        ))
                except (psutil.AccessDenied, psutil.NoSuchProcess,
                        psutil.ZombieProcess):
                    continue
            return procesos
        except Exception as exc:      # noqa: BLE001
            ULTIMO_ERROR = f"psutil: {exc}"

    # --- respaldo: parse de 'ps' ---
    try:
        out = subprocess.run(
            ["ps", "ax", "-weo", ",".join(PS_COLUMNS), "--no-headings"],
            capture_output=True, text=True, check=True,
        ).stdout
    except FileNotFoundError:
        if not ULTIMO_ERROR:
            ULTIMO_ERROR = "'ps' no está disponible (sistema sin procps instalado)."
        return []
    except subprocess.CalledProcessError as exc:
        if not ULTIMO_ERROR:
            ULTIMO_ERROR = f"ps falló: {exc.stderr.strip()}"
        return []

    for line in out.splitlines():
        proc_line = line.split()
        # El comando puede llevar más tokens (igual que el original)
        if len(proc_line) < len(PS_COLUMNS):
            continue
        try:
            pid, rss, pmem, vsize, uname, pcpu, start, state, group, nice, cputime, session = proc_line[:12]
            cmd = " ".join(proc_line[12:])
            procesos.append(Process(
                pid=int(pid),
                rss=int(rss) * 1024,
                pmem=float(pmem),
                vsize=int(vsize) * 1024,
                uname=uname,
                pcpu=float(pcpu),
                start_time=start,
                state=state,
                group=group,
                nice=int(nice),
                cputime=cputime,
                session=session,
                cmd=cmd,
            ))
        except ValueError:
            continue
    return procesos


def current_user() -> str:
    return getpass.getuser()


# (org.aulasmentor.controlcenter.elevar, auth_admin_keep) recuerda la
# contraseña durante la sesión; pkexec kill directo no está cubierto por
# esa regla (pedía contraseña cada vez y por cada proceso ajeno).
AYUDANTE = "/usr/lib/control-center/cc-priv"


def elevar(guion: str) -> None:
    """Ejecuta un guion como root por la pasarela polkit propia;
    si el módulo corre suelto (sin paquete), pkexec genérico."""
    if os.path.exists(AYUDANTE):
        subprocess.run(["pkexec", AYUDANTE, guion], check=True)
    else:
        subprocess.run(["pkexec", guion], check=True)


def kill(pid: int, force: bool = False) -> bool:
    """Termina UN proceso: True si se pudo."""
    return kill_many([pid], force=force) == 1


def kill_many(pids: list[int], force: bool = False) -> int:
    """Termina varios procesos en UNA sola elevación: los tuyos con kill
    directo; los de otros usuarios, agrupados en un mismo guion que sube
    por la pasarela. Devuelve cuántos se enviaron realmente."""
    dueno = {p.pid: p.uname for p in get_processes()}
    yo = current_user()
    mios = [p for p in pids if dueno.get(p) == yo]
    ajenos = [p for p in pids if dueno.get(p) != yo]
    ok = 0
    args_senal = ["-9"] if force else []
    for p in mios:
        try:
            subprocess.run(["kill", *args_senal, str(p)], check=True)
            ok += 1
        except (subprocess.CalledProcessError, ProcessLookupError):
            pass
    if ajenos:
        try:
            with tempfile.TemporaryDirectory(prefix="cc-proc-") as tmp:
                guion = Path(tmp) / "operar.sh"
                ordenes = "".join(
                    f"kill {'-9 ' if force else ''}{int(p)}\n" for p in ajenos)
                guion.write_text("#!/bin/sh\nset -e\n" + ordenes,
                                 encoding="utf-8")
                guion.chmod(0o755)
                elevar(str(guion))
            ok += len(ajenos)
        except subprocess.CalledProcessError:
            pass
    return ok


def print_table(processes: list[Process]) -> None:
    print(f"{'PID':<8} {'%CPU':>6} {'%MEM':>6} {'MEM RES':>10} {'USUARIO':<12} ESTADO PROCESO")
    print("-" * 100)
    for p in processes:
        cmd = p.cmd[:46]
        print(
            f"{p.pid:<8} {p.pcpu:>6.1f} {p.pmem:>6.1f} "
            f"{format_bytes(p.rss):>10} {p.uname:<12} {p.state:^5}   {cmd}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gestor de procesos estilo Stacer (reescritura en Python)."
    )
    parser.add_argument("filtro", nargs="?", help="filtrar por nombre de proceso (admite regex)")
    parser.add_argument("--todos", action="store_true",
                        help="mostrar procesos de todos los usuarios")
    parser.add_argument("--orden", choices=["cpu", "memoria", "pid"], default="cpu",
                        help="criterio de ordenación (por defecto: cpu)")
    parser.add_argument("--matar", type=int, metavar="PID", help="terminar el proceso indicado")
    parser.add_argument("--forzar", action="store_true", help="con --matar, usar kill -9")
    args = parser.parse_args()

    if args.matar:
        ok = kill(args.matar, force=args.forzar)
        print(f"✔ Proceso {args.matar} terminado." if ok
              else f"✖ No se pudo terminar {args.matar} (¿existe? ¿permisos?).")
        return

    processes = get_processes()
    username = current_user()

    # Stacer filtra por usuario actual salvo que actives "Todos los procesos"
    if not args.todos:
        processes = [p for p in processes if p.uname == username]

    # Búsqueda por regex sobre el nombre (como on_txtProcessSearch_textChanged)
    if args.filtro:
        pattern = args.filtro.replace("*", ".*")
        rx = re.compile(pattern, re.IGNORECASE)
        processes = [p for p in processes if rx.search(p.cmd)]

    # Ordenación (Stacer ordena por %CPU descendente por defecto)
    key = {"cpu": lambda p: p.pcpu, "memoria": lambda p: p.pmem, "pid": lambda p: p.pid}[args.orden]
    processes.sort(key=key, reverse=args.orden != "pid")

    print(f"Procesos ({len(processes)})\n")
    print_table(processes)


if __name__ == "__main__":
    main()
