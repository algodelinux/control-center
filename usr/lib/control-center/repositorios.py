


#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestor de repositorios APT (inspirado en AptSourceTool de Stacer)

Lee /etc/apt/sources.list y /etc/apt/sources.list.d/*.list y *.sources
(formato deb822). Permite listar, activar, desactivar y eliminar repositorios.
Soporta también ficheros .list con opciones "[arch=amd64]".

Uso:
  python3 repositorios.py                                -> lista los repos
  python3 repositorios.py --desactivar "ppa:usuario/repo" -> comenta la línea
  python3 repositorios.py --activar "URL"                 -> descomenta la línea
  python3 repositorios.py --eliminar "URL"                -> borra la línea

La búsqueda es por URI o por cualquier parte de la línea (¡usa el listado
para copiar el identificador exacto!). Los cambios usan pkexec (como Stacer).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

SOURCES_LIST = Path("/etc/apt/sources.list")
SOURCES_LIST_D = Path("/etc/apt/sources.list.d")

# Pasarela única de pkexec del paquete: su regla polkit
# (org.aulasmentor.controlcenter.elevar, auth_admin_keep) recuerda la
# contraseña durante la sesión: NO se vuelve a pedir por cada operación.
AYUDANTE = "/usr/lib/control-center/cc-priv"


def elevar(guion: str) -> None:
    """Ejecuta un guion con pkexec, por la pasarela si está instalada
    (contraseña recordada); si no (módulos sueltos), pkexec directo."""
    if os.path.exists(AYUDANTE):
        subprocess.run(["pkexec", AYUDANTE, guion], check=True)
    else:
        subprocess.run(["pkexec", guion], check=True)


def _como_root(guion: Path) -> tuple[bool, str]:
    # Ejecuta un guion sh como administrador: directo si ya somos
    # root, si no por la pasarela polkit (regla propia con contraseña
    # recordada; pkexec DIRECTO sobre otra orden -como
    # add-apt-repository- no está cubierto por la regla y falla).
    # Devuelve (ok, mensaje): el mensaje es el stderr real del guion.
    try:
        if os.geteuid() == 0:            # ya somos root: sin pkexec
            p = subprocess.run(["sh", str(guion)], capture_output=True,
                               timeout=600)
        elif os.path.exists(AYUDANTE):  # pasarela del paquete
            p = subprocess.run(["pkexec", AYUDANTE, str(guion)],
                               capture_output=True, timeout=600)
        else:                            # módulo suelto: pkexec directo
            p = subprocess.run(["pkexec", str(guion)], capture_output=True,
                               timeout=600)
    except Exception as e:  # noqa: BLE001
        return False, f"pkexec no pudo ejecutar la acción: {e}"
    if p.returncode == 0:
        return True, ""
    err = (p.stderr or b"").decode(errors="replace").strip()
    return False, (err[-400:] if err else
                   f"la orden terminó con código {p.returncode}")


def apt_update(progreso=None, avisos: list[str] | None = None) -> bool:
    """Ejecuta 'apt-get update' con permisos de administrador (por la
    pasarela polkit, como el resto de operaciones con privilegios).
    'progreso', si se da, recibe en vivo cada línea de salida de apt
    («Obj:», «Des:», «Err:»…) para pintarla en la interfaz; ojo: se
    llama desde el hilo de trabajo, no desde el hilo de GTK. Devuelve
    True si apt terminó bien. La salida completa de apt va al stdout
    del proceso elevado y pkexec la reenvía, así que se lee en vivo.

    'avisos', si se da, es una lista que se RELLENA en el sitio con
    los avisos y errores de apt (líneas 'W:', 'E:', 'N:'), para que
    la GUI y el CLI puedan mostrarlos y decidir correcciones (petición
    de Esteban: «Actualizar listas» debe enseñar si un repositorio
    falla o usa una clave débil)."""
    with tempfile.TemporaryDirectory(prefix="cc-repos-") as tmp:
        guion = Path(tmp) / "actualizar.sh"
        guion.write_text("#!/bin/sh\nexec apt-get update\n",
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
            if avisos is not None and linea.startswith(("W:", "E:", "N:")):
                avisos.append(linea.rstrip("\n"))
            if progreso:
                progreso(linea.rstrip("\n"))
        return proc.wait() == 0


def arquitectura_nativa() -> str:
    """Arquitectura principal de este sistema según dpkg (amd64,
    arm64…). Es la que se declara en 'Architectures:' al corregir un
    repositorio que no sirve una arquitectura extra (p. ej. i386)."""
    try:
        return subprocess.run(
            ["dpkg", "--print-architecture"],
            capture_output=True, text=True).stdout.strip() or "amd64"
    except Exception:  # noqa: BLE001
        return "amd64"


def _omisiones_arquitectura(avisos) -> list[tuple[str, str, str]]:
    """Tripletas (URI, suite, arquitectura) de cada aviso de apt
    'Omitiendo el uso del fichero… no admite la arquitectura «i386»'
    (en inglés 'Skipping acquire … doesn't support architecture');
    apt nombra EXACTAMENTE el repositorio y la arquitectura que no
    sirve, con «…» o '…' según el locale."""
    resultado = []
    for a in avisos or []:
        if "Omitiendo" not in a and "Skipping" not in a:
            continue
        m = re.search(
            r"[«'\"](https?://[^«'»\"\s]+)\s+(\S+?)\s+\S+?[»'\"]", a)
        arch = re.search(
            r"(?:arquitectura|architecture)\s*[«'\"]([^«'»\"\s]+)", a)
        if m and arch:
            resultado.append((m.group(1), m.group(2), arch.group(1)))
    return resultado


def sanear_arquitecturas(avisos: list[str]) ->\
        tuple[list[tuple[AptSource, str]], list[str]]:
    """Corrige, en UNA sola elevación, los avisos de apt de repositorios
    que no sirven una arquitectura (petición de Esteban: «tan sencillo
    como añadir la arquitectura válida al fichero»): a cada estrofa
    .sources del repositorio avisado que aún NO declare 'Architectures:'
    se le añade 'Architectures: <nativa>' (p. ej. amd64), con lo que apt
    deja de pedirle los Packages de i386 que no tiene.

    Solo se tocan estrofas deb822 (.sources); los .list de una línea
    no se corrigen aquí y quedan en 'omitidas' con el motivo. Devuelve
    (corregidas, omitidas) donde corregidas empareja cada AptSource con
    la arquitectura declarada."""
    omisiones = _omisiones_arquitectura(avisos)
    if not omisiones:
        return [], []
    nativa = arquitectura_nativa()
    pendientes = {(u.rstrip("/"), s)
                  for u, s, _a in omisiones}
    corregidas: list[tuple[AptSource, str]] = []
    motivos: list[str] = []
    mapa: dict[Path, dict[int, str]] = {}
    atendiadas = set()
    for s in get_source_list():
        if s.block is None:
            continue                      # solo estrofas .sources
        bloque = _bloque_de(s)
        if not bloque:
            continue
        if any(re.match(r"^\s*Architectures\s*:", l, re.IGNORECASE)
               for l in bloque):
            continue
        uri = str(s.uri).rstrip("/")
        s_suites = {x.strip() for x in str(s.suites).split()}
        pareja = next((p for p in pendientes
                       if p[0] == uri and p[1] in s_suites), None)
        if pareja is None:
            pareja = next((p for p in pendientes if p[0] == uri), None)
        if pareja is None:
            continue
        mapa.setdefault(s.file_path, {})[s.block] = f"Architectures: {nativa}"
        corregidas.append((s, nativa))
        atendiadas.add(pareja)
        pendientes.discard(pareja)
    escrituras = []
    for ruta, por_bloque in mapa.items():
        bloques = _split_blocks(read_file(ruta))
        for indice, linea in por_bloque.items():
            if 0 <= indice < len(bloques):
                bloques[indice] = bloques[indice] + [linea]
        lineas: list[str] = []
        for bloque in bloques:
            lineas += bloque + [""]
        while lineas and not lineas[-1].strip():
            lineas.pop()
        escrituras.append((ruta, lineas))
    if escrituras:
        write_files(escrituras)
    for s in get_source_list():
        if s.block is not None:
            continue
        for u, _suite in list(pendientes):
            if str(s.uri).rstrip("/") == u:
                motivos.append(
                    f"«{u}» está en {s.file_path.name} (formato .list "
                    "de una línea): añádele a mano [arch=nativa] a su "
                    "línea deb.")
                pendientes.discard((u, _suite))
    for u, suite in pendientes:
        motivos.append(
            f"«{u} {suite}»: no se encontró su fichero de fuentes.")
    return corregidas, motivos


# ------------------------------------------------ repositorios recomendados

RECOMENDADOS: list[dict] = [
    {
        "id": "firefox",
        "nombre": "Firefox (Mozilla Team PPA)",
        "desc": "el Firefox clásico en .deb, siempre actualizado, "
                "en vez del snap de Ubuntu",
        "tipo": "ppa",
        "orden": "ppa:mozillateam/ppa",
        "marca": "mozillateam/ppa",
    },
    {
        "id": "google-chrome",
        "nombre": "Google Chrome (estable)",
        "desc": "repositorio oficial de Google para Chrome estable",
        "tipo": "deb822",
        "sources": ("Types: deb\n"
                    "URIs: https://dl.google.com/linux/chrome/deb/\n"
                    "Suites: stable\n"
                    "Components: main\n"
                    "Signed-By: /etc/apt/keyrings/google-chrome.asc\n"),
        "clave_url": "https://dl.google.com/linux/linux_signing_key.pub",
        "marca": "dl.google.com/linux/chrome",
    },
    {
        "id": "vivaldi",
        "nombre": "Vivaldi (estable)",
        "desc": "repositorio oficial del navegador Vivaldi",
        "tipo": "deb822",
        "sources": ("Types: deb\n"
                    "URIs: https://repo.vivaldi.com/stable/deb/\n"
                    "Suites: stable\n"
                    "Components: main\n"
                    "Signed-By: /etc/apt/keyrings/vivaldi.asc\n"),
        "clave_url": "https://repo.vivaldi.com/archive/linux_signing_key.pub",
        "marca": "repo.vivaldi.com",
    },
    {
        "id": "libreoffice",
        "nombre": "LibreOffice (PPA del proyecto)",
        "desc": "el PPA de LibreOffice, con versiones más nuevas que "
                "las de Ubuntu",
        "tipo": "ppa",
        "orden": "ppa:libreoffice/ppa",
        "marca": "libreoffice/ppa",
    },
]


def _textos_fuentes() -> list[str]:
    """Contenido de todos los ficheros de fuentes de apt (para
    detectar si un repositorio recomendado ya está en las listas)."""
    textos: list[str] = []
    ficheros = [SOURCES_LIST, *sorted(SOURCES_LIST_D.glob("*.list")),
                *sorted(SOURCES_LIST_D.glob("*.sources"))]
    for p in ficheros:
        try:
            textos.append(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    return textos


def recomendado_presente(rec: dict) -> bool:
    """¿El repositorio recomendado ya figura en las fuentes de apt?"""
    marca = rec.get("marca", rec["id"])
    return any(marca in texto for texto in _textos_fuentes())


def recomendados() -> list[dict]:
    """El catálogo de recomendados con su estado (presente o no)."""
    return [dict(r, presente=recomendado_presente(r)) for r in RECOMENDADOS]


def add_recomendado(rec: dict) -> tuple[bool, str]:
    # Añade UN repositorio recomendado con una sola elevación.
    # PPA (mozillateam, libreoffice): guion 'add-apt-repository -y'
    # elevado por la PASARELA polkit (regla propia), no con pkexec
    # directo, que no está autorizado por ella y puede fallar.
    # Externo (chrome, vivaldi): la clave se descarga como usuario
    # (wget o curl) y clave + .sources se instalan por la pasarela.
    # Devuelve (ok, mensaje): si ok es False, mensaje explica el
    # PORQUÉ (stderr real, sin red, clave inalcanzable...).
    try:
        with tempfile.TemporaryDirectory(prefix="cc-repos-") as tmp:
            if rec["tipo"] == "ppa":
                guion = Path(tmp) / "anadir.sh"
                guion.write_text(
                    "#!/bin/sh\nset -e\n"
                    f'add-apt-repository -y "{rec["orden"]}"\n',
                    encoding="utf-8")
                return _como_root(guion)
            descarga = subprocess.run(
                ["sh", "-c",
                 f"wget -qO- '{rec['clave_url']}' "
                 f"|| curl -fsSL '{rec['clave_url']}'"],
                capture_output=True, timeout=90)
            if descarga.returncode != 0 or not descarga.stdout.strip():
                return False, ("no se pudo descargar la clave de firma "
                               f"desde {rec['clave_url']} (¿sin red?)")
            clave = Path(tmp) / f"{rec['id']}.asc"
            clave.write_bytes(descarga.stdout)
            fich = Path(tmp) / f"{rec['id']}.sources"
            # los repositorios externos (Chrome, Vivaldi) solo sirven
            # la arquitectura nativa: se declara desde el principio y
            # así nunca aparecen avisos de «no admite la arquitectura
            # i386» en equipos multiarquitectura (ver sanear_arquitecturas)
            fich.write_text(
                rec["sources"] + f"Architectures: {arquitectura_nativa()}\n",
                encoding="utf-8")
            destino_clave = f"/etc/apt/keyrings/{rec['id']}.asc"
            destino_sources = (f"/etc/apt/sources.list.d/"
                               f"{rec['id']}.sources")
            guion = Path(tmp) / "anadir.sh"
            guion.write_text(
                "#!/bin/sh\nset -e\nmkdir -p /etc/apt/keyrings\n"
                f'install -m 0644 "{clave}" "{destino_clave}"\n'
                f'install -m 0644 "{fich}" "{destino_sources}"\n',
                encoding="utf-8")
            return _como_root(guion)
    except Exception as e:  # noqa: BLE001
        return False, f"error inesperado: {e}"


def remove_recomendado(rec: dict) -> tuple[bool, str]:
    # quita un repositorio recomendado (lo contrario de
    # add_recomendado): borra los ficheros de fuentes de apt que lo
    # contengan (por nombre exacto del catálogo o por su 'marca' en el
    # texto) más la clave de firma de /etc/apt/keyrings/<id>.asc.
    # Todo en una sola elevación. Si ya no estaba: (True, "").
    try:
        ficheros: list[Path] = []
        candidatos = [SOURCES_LIST_D / f"{rec['id']}.sources",
                      SOURCES_LIST_D / f"{rec['id']}.list", *sorted(
                          SOURCES_LIST_D.glob(f"{rec['id']}*.list")),
                      *sorted(SOURCES_LIST_D.glob(
                          f"{rec['id']}*.sources"))]
        for f in candidatos:
            if f.is_file() and f not in ficheros:
                ficheros.append(f)
        try:
            textos = _textos_fuentes()
        except OSError:  # noqa: BLE001
            textos = []
        if any(rec.get("marca", rec["id"]) in x for x in textos):
            for f in sorted(SOURCES_LIST_D.glob("*.list")) + sorted(
                    SOURCES_LIST_D.glob("*.sources")):
                try:
                    if (rec["marca"] in
                            f.read_text(errors="ignore")
                            and f not in ficheros):
                        ficheros.append(f)
                except OSError:  # noqa: BLE001
                    pass
        keyring = Path("/etc/apt/keyrings") / f"{rec['id']}.asc"
        if keyring.exists():
            ficheros.append(keyring)
        if not ficheros:
            return True, ""            # ya no estaba: no es error
        with tempfile.TemporaryDirectory(prefix="cc-repos-") as tmp:
            guion = Path(tmp) / "quitar.sh"
            cuerpo = "".join(f'rm -f -- "{f}"\n' for f in ficheros)
            guion.write_text("#!/bin/sh\nset -e\n" + cuerpo,
                             encoding="utf-8")
            return _como_root(guion)
    except Exception as e:  # noqa: BLE001
        return False, f"error inesperado: {e}"


@dataclass
class AptSource:
    """Equivalente a la struct APTSource de Stacer."""
    file_path: Path
    line_index: int | None   # índice en ficheros .list
    is_source: bool         # deb-src / rpm-src
    uri: str
    suites: str
    components: str
    options: str
    is_active: bool
    block: int | None = None  # índice de estrofa en ficheros deb822

    @property
    def source(self) -> str:
        """Reconstruye la línea 'deb URI SUITE COMPONENTES'."""
        return " ".join(
            x for x in (
                ("deb-src" if self.is_source else "deb"),
                self.options,
                self.uri, self.suites, self.components,
            ) if x
        )


def read_file(path: Path) -> list[str]:
    try:
        return path.read_text().splitlines()
    except (FileNotFoundError, PermissionError):
        return []


def write_files(escrituras: list[tuple[Path, list[str]]],
               renombres: list[tuple[Path, Path]] = ()) -> None:
    """Aplica TODAS las escrituras y renombrados de golpe con UNA sola
    elevación pkexec (antes pedía la contraseña por cada fichero).

    escrituras: lista de (ruta, líneas); líneas vacías -> borrar fichero.
    renombres:  lista de (origen, destino); el destino queda en 0644.
    """
    borrar = [p for p, ls in escrituras
              if not [l for l in ls if l.strip()]]
    escribir = [(p, "\n".join(ls) + "\n") for p, ls in escrituras
                if [l for l in ls if l.strip()]]
    if os.geteuid() == 0:
        for p in borrar:
            p.unlink(missing_ok=True)
        for p, datos in escribir:
            p.write_text(datos)
            os.chmod(p, 0o644)
        for origen, destino in renombres:
            if origen.exists():
                origen.rename(destino)
                os.chmod(destino, 0o644)
        return
    # usuario normal: guion temporal con todas las operaciones y UN pkexec
    with tempfile.TemporaryDirectory(prefix="cc-repos-") as tmp:
        ordenes = []
        for i, (p, datos) in enumerate(escribir):
            fuente = Path(tmp) / f"contenido-{i}"
            fuente.write_text(datos, encoding="utf-8")
            ordenes.append(f'install -m 0644 "{fuente}" "{p}"')
        for p in borrar:
            ordenes.append(f'rm -f "{p}"')
        for origen, destino in renombres:
            ordenes.append(f'mv "{origen}" "{destino}"')
            ordenes.append(f'chmod 0644 "{destino}" 2>/dev/null || true')
        guion = Path(tmp) / "aplicar.sh"
        guion.write_text("#!/bin/sh\nset -e\n" + "\n".join(ordenes) + "\n",
                         encoding="utf-8")
        guion.chmod(0o755)
        elevar(str(guion))


def write_file(path: Path, lines: list[str]) -> None:
    """Escribe (o borra) UN fichero; también en una sola elevación."""
    write_files([(path, lines)])


def parse_list_line(line: str, file_path: Path, idx: int) -> AptSource | None:
    """Parsea una línea 'deb [opts] URI suite componentes' de un .list."""
    clean = line.strip()
    if not re.search(r"^\s{0,}#{0,}\s{0,}(deb|deb-src)", clean):
        return None
    source = AptSource(
        file_path=file_path, line_index=idx,
        is_source=False, uri="", suites="", components="",
        options="", is_active=clean.startswith("deb"),
    )
    clean = clean.lstrip("#").strip()
    if match := re.search(r"\s\[.*\]", clean):
        source.options = match.group(0).strip()
        clean = re.sub(r"\s\[.*\]", "", clean)
    cols = clean.split()
    if len(cols) < 3:
        return None
    source.is_source = cols[0] == "deb-src"
    source.uri = cols[1]
    source.suites = cols[2]
    source.components = " ".join(cols[3:])
    return source


def _split_blocks(lines: list[str]) -> list[list[str]]:
    """Divide un fichero deb822 en estrofas separadas por líneas en blanco."""
    blocks, cur = [], []
    for line in lines:
        if line.strip():
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def _apply_enabled(block: list[str], active: bool) -> list[str]:
    """Fija Enabled: yes/no en una estrofa deb822 (equivale al campo que
    usaba Stacer: lo quita si está activo, lo pone a 'no' si no)."""
    new_block, done = [], False
    for line in block:
        if re.match(r"^Enabled\s*:", line):
            new_block.append("Enabled: yes" if active else "Enabled: no")
            done = True
        else:
            new_block.append(line)
    if not done and not active:
        new_block.append("Enabled: no")
    return new_block


def parse_sources_file(path: Path) -> list[AptSource]:
    """Parsea un fichero deb822 (.sources)."""
    sources = []
    for block_index, block in enumerate(_split_blocks(read_file(path))):
        fields = dict(
            m.groups()
            for m in (
                re.match(r"([^:]+):\s*(.*)", l)
                for l in block
            ) if m
        )
        if "deb" not in fields.get("Types", ""):
            continue
        sources.append(AptSource(
            file_path=path, line_index=None,
            is_source="deb-src" in fields.get("Types", ""),
            uri=fields.get("URIs", ""),
            suites=fields.get("Suites", ""),
            components=fields.get("Components", ""),
            options="",
            is_active=fields.get("Enabled", "yes").lower() == "yes",
            block=block_index,
        ))
    return sources


def get_source_list(
    sources_list: Path = SOURCES_LIST,
    sources_list_d: Path = SOURCES_LIST_D,
) -> list[AptSource]:
    """Equivalente a AptSourceTool::getSourceList."""
    result = []
    files = [sources_list]
    if sources_list_d.is_dir():
        files += sorted(sources_list_d.glob("*.list"))
        files += sorted(sources_list_d.glob("*.sources"))
    for f in files:
        if not f.is_file():
            continue
        if f.suffix == ".sources":
            result += parse_sources_file(f)
        else:
            for idx, line in enumerate(read_file(f)):
                if s := parse_list_line(line, f, idx):
                    result.append(s)
    return result


def find(sources: list[AptSource], needle: str) -> list[AptSource]:
    """Busca repos cuyo URI (o línea completa) contenga 'needle'."""
    needle = needle.lower()
    return [
        s for s in sources
        if needle in s.uri.lower() or needle in s.source.lower()
    ]


def set_status(src: AptSource, active: bool) -> bool:
    """Equivalente a AptSourceTool::changeStatus (soporta .list y deb822)."""
    # --- ficheros deb822 (.sources), como el original ---
    if src.file_path.suffix == ".sources" and src.block is not None:
        blocks = _split_blocks(read_file(src.file_path))
        if not (0 <= src.block < len(blocks)):
            return False
        blocks[src.block] = _apply_enabled(blocks[src.block], active)
        lines = [line for block in blocks for line in block + [""]]
        while lines and not lines[-1].strip():
            lines.pop()
        write_file(src.file_path, lines)
        return True

    # --- ficheros .list: comentar/descomentar la línea ---
    lines = read_file(src.file_path)
    if src.line_index is None or src.line_index >= len(lines):
        return False
    line = lines[src.line_index]
    if active:
        new_line = line.lstrip("#").strip()
    else:
        clean = line.lstrip("#").strip()
        new_line = f"# {clean}" if not line.startswith("#") else line
    lines[src.line_index] = new_line
    write_file(src.file_path, lines)
    return True


def remove(src: AptSource) -> bool:
    """Equivalente a AptSourceTool::removeAPTSource (.list y deb822)."""
    # --- ficheros deb822: elimina la estrofa completa ---
    if src.file_path.suffix == ".sources" and src.block is not None:
        blocks = _split_blocks(read_file(src.file_path))
        if not (0 <= src.block < len(blocks)):
            return False
        blocks.pop(src.block)
        lines = [line for block in blocks for line in block + [""]]
        while lines and not lines[-1].strip():
            lines.pop()
        write_file(src.file_path, lines)
        return True

    # --- ficheros .list: elimina la línea ---
    lines = read_file(src.file_path)
    if src.line_index is None or src.line_index >= len(lines):
        return False
    lines.pop(src.line_index)
    write_file(src.file_path, lines)
    return True


def find_duplicates(sources: list[AptSource] | None = None
                    ) -> dict[tuple, list[AptSource]]:
    """Repositorios ACTIVOS repetidos (misma URI, suites y componentes,
    sin distinguir mayúsculas ni la barra final de la URI).

    Solo se agrupan los activos: una copia comentada no molesta a apt
    y no se elimina. deb y deb-src se consideran repos distintos.
    Devuelve {clave: [entradas]} con las claves que se repiten."""
    if sources is None:
        sources = get_source_list()
    grupos: dict[tuple, list[AptSource]] = {}
    for s in sources:
        if not s.is_active:
            continue
        clave = (s.is_source, s.uri.strip().lower().rstrip("/"),
                 s.suites, s.components)
        grupos.setdefault(clave, []).append(s)
    return {k: v for k, v in grupos.items() if len(v) > 1}


def remove_duplicates(sources: list[AptSource] | None = None
                      ) -> list[AptSource]:
    """Elimina las copias SOBRANTES de repos repetidos (queda una sola).

    Se conserva la primera aparición de cada grupo; las demás se
    eliminan de sus ficheros (.list o estrofas .sources), agrupando
    TODO en una sola elevación pkexec. Devuelve las entradas borradas."""
    grupos = find_duplicates(sources)
    sobran = [s for grupo in grupos.values() for s in grupo[1:]]
    if not sobran:
        return []
    por_fichero: dict[Path, dict] = {}
    for s in sobran:
        info = por_fichero.setdefault(s.file_path,
                                      {"lineas": [], "bloques": []})
        if s.file_path.suffix == ".sources" and s.block is not None:
            info["bloques"].append(s.block)
        elif s.line_index is not None:
            info["lineas"].append(s.line_index)
    escrituras = []
    for path, info in por_fichero.items():
        if path.suffix == ".sources":
            blocks = _split_blocks(read_file(path))
            for b in sorted(set(info["bloques"]), reverse=True):
                if 0 <= b < len(blocks):
                    blocks.pop(b)
            lines = [ln for blk in blocks for ln in blk + [""]]
            while lines and not lines[-1].strip():
                lines.pop()
        else:
            lines = read_file(path)
            for i in sorted(set(info["lineas"]), reverse=True):
                if 0 <= i < len(lines):
                    lines.pop(i)
        escrituras.append((path, lines))
    write_files(escrituras)
    return sobran


def add_repository(repository: str, is_source: bool = False) -> None:
    """Equivalente a AptSourceTool::addRepository (usa add-apt-repository)."""
    if not repository:
        return
    with tempfile.TemporaryDirectory(prefix="cc-repos-") as tmp:
        extra = "-s " if is_source else ""
        guion = Path(tmp) / "anadir.sh"
        guion.write_text(
            "#!/bin/sh\nset -e\n"
            f'add-apt-repository -y {extra}"{repository}"\n',
            encoding="utf-8")
        ok, err = _como_root(guion)
        if not ok:
            raise RuntimeError(err or "add-apt-repository falló")


def edit_source(src: AptSource, uri: str, suites: str,
                components: str, options: str | None = None,
                arquitecturas: str | None = None) -> bool:
    """Edita URI, Suite(s) y Componentes (y las opciones en .list) de un
    repositorio existente, preservando el resto del fichero y el estado
    activo/inactivo. Devuelve True si se guardó correctamente.

    'arquitecturas', si se da (None = no tocar), añade, modifica o
    ELIMINA la arquitectura del repositorio (petición de Esteban):
    la línea 'Architectures:' en estrofas .sources o la opción arch=
    en .list. Cadena vacía significa «sin arquitecturas declaradas»
    (apt pedirá todas las del sistema; es el estado original de
    casi todos los repositorios)."""
    uri, suites = uri.strip(), suites.strip()
    components = " ".join(components.split())
    if not uri or not suites:
        return False
    if arquitecturas is not None:
        arquitecturas = " ".join(arquitecturas.split())

    # --- ficheros deb822 (.sources): retoca los campos de la estrofa ---
    if src.file_path.suffix == ".sources" and src.block is not None:
        blocks = _split_blocks(read_file(src.file_path))
        if not (0 <= src.block < len(blocks)):
            return False
        campos = {"URIs": uri, "Suites": suites}
        if components:
            campos["Components"] = components
        nuevos, vistos = [], set()
        vistos_arq = False
        for linea in blocks[src.block]:
            m = re.match(r"([A-Za-z][A-Za-z-]*)\s*:", linea)
            campo = m.group(1) if m else None
            if campo in campos:
                if campo in vistos:      # segunda aparición: se descarta
                    continue
                vistos.add(campo)
                nuevos.append(f"{campo}: {campos[campo]}")
            elif campo and campo.lower() == "architectures":
                vistos_arq = True
                if arquitecturas is None:
                    nuevos.append(linea)   # no se toca
                elif arquitecturas:
                    nuevos.append(f"Architectures: {arquitecturas}")
                # arquitecturas="" (vacía): la línea se ELIMINA
            elif campo == "Components" and not components:
                continue                # componentes vacíos: se elimina
            else:
                nuevos.append(linea)
        for campo, valor in campos.items():   # campos ausentes: se insertan
            if campo not in vistos:
                nuevos.insert(1, f"{campo}: {valor}")
        if (arquitecturas is not None and arquitecturas
                and not vistos_arq):
            nuevos.append(f"Architectures: {arquitecturas}")
        blocks[src.block] = nuevos
        lines = [line for block in blocks for line in block + [""]]
        while lines and not lines[-1].strip():
            lines.pop()
        write_file(src.file_path, lines)
        return True

    # --- ficheros .list: reescribe la línea completa ---
    lines = read_file(src.file_path)
    if src.line_index is None or src.line_index >= len(lines):
        return False
    if arquitecturas is not None and options is not None:
        # arch= pasa a vivir en las propias opciones: un solo sitio
        options = _fijar_arch(options, arquitecturas)
    partes = ["deb-src" if src.is_source else "deb"]
    if options is not None:
        opciones = " ".join(options.split())
        if opciones:
            partes.append(opciones)
    partes.append(uri)
    partes.append(suites)
    if components:
        partes.append(components)
    nueva = " ".join(partes)
    if not src.is_active:
        nueva = f"# {nueva}"
    lines[src.line_index] = nueva
    write_file(src.file_path, lines)
    return True


# ------------------------------------------------- conversión .list -> .sources


def _parse_options(options: str) -> dict[str, str]:
    """Convierte '[arch=amd64 signed-by=/x]' en {'arch': 'amd64', ...}."""
    if not options:
        return {}
    inner = options.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    result: dict[str, str] = {}
    for token in inner.split():
        if "=" in token:
            key, value = token.split("=", 1)
            result[key.lower()] = value
    return result


def _serializar_options(d: dict[str, str]) -> str:
    """{'arch': 'amd64', 'signed-by': '/x'} -> '[arch=amd64 signed-by=/x]'
    (orden estable: arch primero, luego firmas y por último el resto)."""
    if not d:
        return ""
    claves = ([k for k in ("arch", "signed-by") if k in d]
              + [k for k in d if k not in ("arch", "signed-by")])
    return "[" + " ".join(f"{k}={d[k]}" for k in claves) + "]"


def _fijar_arch(options: str, arquitecturas: str) -> str:
    """Sustituye (o ELIMINA, si se da vacía) la opción arch= de las
    opciones de una línea .list, preservando las demás."""
    d = _parse_options(options)
    arqs = " ".join(arquitecturas.split())
    if arqs:
        d["arch"] = arqs
    else:
        d.pop("arch", None)
    return _serializar_options(d)


def arquitecturas_de(src: AptSource) -> str:
    """Arquitecturas DECLARADAS de un repositorio: el valor de
    'Architectures:' en estrofas deb822 (.sources) o el de arch= en
    .list; cadena vacía si no declara ninguna (apt entonces pide
    todas las arquitecturas del sistema, y avisará de las que el
    repositorio no sirve: ver sanear_arquitecturas)."""
    if (src.file_path.suffix == ".sources"
            and getattr(src, "block", None) is not None):
        for l in _bloque_de(src):
            m = re.match(r"^\s*Architectures\s*:\s*(.*?)\s*$", l,
                         re.IGNORECASE)
            if m:
                return m.group(1)
        return ""
    return _parse_options(getattr(src, "options", "") or "").get(
        "arch", "")


def _entry_to_stanza(e: AptSource) -> list[str]:
    """Construye una estrofa deb822 a partir de una entrada de .list."""
    lines = [f"Types: {'deb-src' if e.is_source else 'deb'}"]
    lines.append(f"URIs: {e.uri}")
    lines.append(f"Suites: {e.suites}")
    if e.components:
        lines.append(f"Components: {e.components}")
    opts = _parse_options(e.options)
    if "arch" in opts:
        lines.append(f"Architectures: {opts['arch']}")
    if "lang" in opts:
        lines.append(f"Languages: {opts['lang']}")
    if "signed-by" in opts:
        lines.append(f"Signed-By: {opts['signed-by']}")
    if "target" in opts:
        lines.append(f"Target: {opts['target']}")
    if opts.get("trusted") == "yes":
        lines.append("Trusted: yes")
    if not e.is_active:
        lines.append("Enabled: no")
    return lines


def convert_list_to_sources(
    list_path: Path,
    sources_list_d: Path | None = None,
    backup: bool = True,
) -> Path | None:
    """Convierte un fichero .list al formato deb822 (.sources).

    - Las líneas comentadas se conservan como estrofas con 'Enabled: no'
    - Las opciones [arch=… signed-by=…] se mapean a Architectures/Signed-By/…
    - El fichero original .list se ELIMINA al quedar convertido
      (el .sources lo sustituye por completo)
    - Devuelve la ruta del .sources creado, o None si no había nada que convertir.
    """
    if sources_list_d is None:
        sources_list_d = SOURCES_LIST_D
    if list_path.suffix != ".list":
        raise ValueError(f"«{list_path}» no es un fichero .list")

    entries = [
        s for s in (
            parse_list_line(line, list_path, idx)
            for idx, line in enumerate(read_file(list_path))
        ) if s is not None
    ]
    if not entries:
        return None

    # destino: el fichero principal sources.list también acaba en sources.list.d/
    if list_path.parent == sources_list_d.parent and list_path.name == "sources.list":
        target = sources_list_d / "debian.sources"
    else:
        target = list_path.with_suffix(".sources")
    if target.exists():
        raise FileExistsError(
            f"«{target}» ya existe; revísalo antes de convertir."
        )

    stanzas = []
    for e in entries:
        stanzas.append(_entry_to_stanza(e))
        stanzas.append([])  # línea en blanco entre estrofas
    if stanzas:
        stanzas.pop()
    lines = [line for stanza in stanzas for line in stanza + [""]]
    while lines and not lines[-1].strip():
        lines.pop()

    # el original .list se elimina una vez creado el .sources; ambas
    # operaciones (escribir el nuevo y borrar el viejo) van en UNA
    # sola elevación
    write_files([(target, lines), (list_path, [])])
    return target


def convert_all_lists(
    sources_list: Path | None = None,
    sources_list_d: Path | None = None,
) -> list[Path]:
    """Convierte todos los .list con entradas (el principal incluido)."""
    if sources_list is None:
        sources_list = SOURCES_LIST
    if sources_list_d is None:
        sources_list_d = SOURCES_LIST_D
    converted = []
    escrituras: list[tuple[Path, list[str]]] = []
    files = [sources_list] + (
        sorted(sources_list_d.glob("*.list")) if sources_list_d.is_dir() else []
    )
    for f in files:
        if not f.is_file():
            continue
        try:
            # plan de conversión SIN escribir: se acumula todo y luego
            # se aplica de golpe (una sola contraseña para la tanda)
            entries = [
                s for s in (
                    parse_list_line(line, f, idx)
                    for idx, line in enumerate(read_file(f))
                ) if s is not None
            ]
            if not entries:
                continue
            if f.parent == sources_list_d.parent and f.name == "sources.list":
                target = sources_list_d / "debian.sources"
            else:
                target = f.with_suffix(".sources")
            if target.exists():
                continue            # no se toca lo ya convertido
            stanzas = []
            for e in entries:
                stanzas.append(_entry_to_stanza(e))
                stanzas.append([])
            if stanzas:
                stanzas.pop()
            lines = [ln for st in stanzas for ln in st + [""]]
            while lines and not lines[-1].strip():
                lines.pop()
            escrituras.append((target, lines))
            escrituras.append((f, []))   # el .list se elimina al convertirlo
            converted.append(f)
        except (ValueError, FileExistsError):
            continue
    if escrituras:
        write_files(escrituras)
    return converted


# ------------------------------------------------ sanear Signed-By (deb822)
#
# apt (Ubuntu 24.04+) avisa «Hace falta «Signed-By» en la entrada
# sources.list(5)» cuando una estrofa .sources de terceros no declara
# la clave con la que está firmado el repositorio. Suele ocurrir con
# estrofas convertidas de .list o con PPAs añadidos por versiones
# antiguas de add-apt-repository: apt sigue funcionando porque las
# claves están en el llavero global «/etc/apt/trusted.gpg».
# «Sanear» añade a cada estrofa un Signed-By: apuntando a la clave
# correcta si se localiza por nombre (en /etc/apt/keyrings,
# /usr/share/keyrings o /etc/apt/trusted.gpg.d) o, como último
# recurso, al propio llavero global. La operación no cambia qué
# claves acepta apt, solo explicita lo que ya usaba, y silencia
# el aviso.

DIRECTORIOS_LLAVES = (
    Path("/etc/apt/keyrings"),
    Path("/usr/share/keyrings"),
    Path("/etc/apt/trusted.gpg.d"),
)
TRUSTED_GPG = Path("/etc/apt/trusted.gpg")

# palabras sin valor para casar nombres de llavero con URIs
_PALABRAS_HUECAS = {
    "www", "com", "net", "org", "io", "ppa", "ubuntu", "debian",
    "deb", "stable", "oldstable", "unstable", "download", "downloads",
    "linux", "apt", "repo", "keyring", "archive", "http", "https",
    "esm", "apps", "content", "search", "launchpad", "launchpadcontent",
    "main", "pool", "dists", "gnupg", "packages", "mirror", "list",
    "sources", "official", "release",
}


def _tokens(texto: str) -> set[str]:
    # palabras significativas (3+ letras, sin palabras huecas)
    return {
        t for t in re.split(r"[^a-z0-9]+", texto.lower())
        if len(t) >= 3 and t not in _PALABRAS_HUECAS
    }


def _tokens_uri(uri: str) -> set[str]:
    # tokens del host y del camino del URI
    m = re.match(r"[a-z+]+://([^/]+)(.*)", uri)
    host = m.group(1) if m else uri
    resto = m.group(2).replace("/", " ") if m else ""
    return _tokens(host) | _tokens(resto)


def detectar_llavero(uri: str) -> Path | None:
    """Llavero cuyo nombre case mejor con el repositorio, o None.

    Recorre los directorios habituales de claves (/etc/apt/keyrings,
    /usr/share/keyrings y /etc/apt/trusted.gpg.d) y devuelve el
    fichero .gpg/.asc que comparta más palabras con el URI.
    """
    candidatos = []
    for d in DIRECTORIOS_LLAVES:
        if d.is_dir():
            candidatos += sorted(
                f for f in d.iterdir()
                if f.is_file() and f.suffix.lower() in (".gpg", ".asc"))
    uri_toks = _tokens_uri(uri)
    mejor, puntos = None, 0
    for f in candidatos:
        comunes = len(_tokens(f.stem) & uri_toks)
        if comunes > puntos:
            mejor, puntos = f, comunes
    return mejor


def _bloque_de(src: AptSource) -> list[str]:
    # estrofa deb822 ORIGINAL de una entrada .sources
    if src.block is None:
        return []
    bloques = _split_blocks(read_file(src.file_path))
    if 0 <= src.block < len(bloques):
        return bloques[src.block]
    return []


def find_missing_signedby(
    sources: list[AptSource] | None = None,
) -> list[tuple[AptSource, Path | None]]:
    """Estrofas .sources sin Signed-By, con el llavero detectado.

    Solo examina entradas deb822 (las .list de una línea usan la
    opción signed-by= y no reciben este aviso de apt).
    """
    if sources is None:
        sources = get_source_list()
    resultado = []
    for s in sources:
        if s.block is None:
            continue
        bloque = _bloque_de(s)
        if not bloque:
            continue
        si_firmada = any(
            re.match(r"^\s*Signed-By\s*:", l, re.IGNORECASE)
            for l in bloque)
        if not si_firmada:
            resultado.append((s, detectar_llavero(s.uri)))
    return resultado


def _llavero_para(clave: Path | None, detectado: Path | None) -> tuple:
    # (llavero, nota): clave explícita > detectada > llavero global
    if clave is not None:
        return clave, "clave indicada"
    if detectado is not None:
        return detectado, "clave detectada por nombre"
    if TRUSTED_GPG.is_file():
        return TRUSTED_GPG, "llavero global (no aísla la clave del repo)"
    return None, "no se encontró ninguna clave"


def sanear_signedby(
    fichero: Path | None = None,
    clave: Path | None = None,
    sources: list[AptSource] | None = None,
) -> tuple[list[tuple[AptSource, Path]], list[tuple[AptSource, str]]]:
    """Añade Signed-By: a las estrofas .sources que lo necesiten.

    fichero: si se da, solo se tocan las estrofas de ese .sources
    (se admite ruta o nombre sin directorio). clave: llavero
    explícito para todas; si no, autodetección por nombre o, en su
    defecto, /etc/apt/trusted.gpg. Todas las escrituras se aplican
    en UNA sola elevación. Devuelve (corregidas, omitidas); una
    entrada omitida arrastra el motivo (normalmente: sin clave).

    Si 'clave' se da pero no existe, lanza ValueError: un Signed-By
    que apunte a un llavero inexistente rompería 'apt update'.
    """
    if clave is not None and not clave.is_file():
        raise ValueError(f"el llavero «{clave}» no existe")
    pend = find_missing_signedby(sources)
    if fichero is not None:
        selector = str(fichero)
        pend = [(s, k) for s, k in pend
                if selector in str(s.file_path)]
    corregidas: list[tuple[AptSource, Path]] = []
    omitidas: list[tuple[AptSource, str]] = []
    # los cambios se agrupan POR FICHERO para no perder estrofas
    mapa_llaveros: dict[Path, dict[int, Path]] = {}
    for s, detectado in pend:
        llavero, nota = _llavero_para(clave, detectado)
        if llavero is None:
            omitidas.append((s, nota))
            continue
        mapa_llaveros.setdefault(s.file_path, {})[s.block] = llavero
        corregidas.append((s, llavero))
    escrituras = []
    for ruta, por_bloque in mapa_llaveros.items():
        bloques = _split_blocks(read_file(ruta))
        for indice, llavero in por_bloque.items():
            if 0 <= indice < len(bloques):
                bloques[indice] = bloques[indice] + \
                    [f"Signed-By: {llavero}"]
        lineas: list[str] = []
        for bloque in bloques:
            lineas += bloque + [""]
        while lineas and not lineas[-1].strip():
            lineas.pop()
        escrituras.append((ruta, lineas))
    if escrituras:
        write_files(escrituras)
    return corregidas, omitidas



def print_table(sources: list[AptSource]) -> None:
    print(f"{'ESTADO':<9} {'TIPO':<8} {'URI':<50} SUITE / COMPONENTES")
    print("-" * 110)
    for s in sources:
        state = "✅ activo" if s.is_active else "⛔ inactivo"
        tipo = "deb-src" if s.is_source else "deb"
        print(f"{state:<9} {tipo:<8} {s.uri:<50} {s.suites} {s.components}")


def apply_action(
    accion: str,
    needle: str,
    sources_list: Path = SOURCES_LIST,
    sources_list_d: Path = SOURCES_LIST_D,
) -> int:
    """Aplica activar/desactivar/eliminar a TODOS los repos que contengan
    'needle'. Re-escanea tras cada cambio: los índices de línea quedan
    obsoletos tras cada mutación. Devuelve el número de cambios realizados."""
    mensajes = {
        "activar": ("✔ Activado: ", "✖ No se pudo activar: "),
        "desactivar": ("✔ Desactivado: ", "✖ No se pudo desactivar: "),
        "eliminar": ("✔ Eliminado: ", "✖ No se pudo eliminar: "),
    }
    ok_msg, err_msg = mensajes[accion]
    hechos = 0
    while True:
        matches = find(get_source_list(sources_list, sources_list_d), needle)
        if not matches:
            break
        m = matches[0]
        ok = (set_status(m, True) if accion == "activar"
              else set_status(m, False) if accion == "desactivar"
              else remove(m))
        print((ok_msg if ok else err_msg) + m.source)
        if not ok:
            break  # evita bucles infinitos si la acción no progresa
        hechos += 1
    return hechos


def _resolve_list_file(arg: str) -> Path:
    """Resuelve 'FICHERO' a una ruta .list: ruta directa, nombre en
    sources.list.d, o el sources.list principal."""
    for candidate in (
        Path(arg),
        SOURCES_LIST_D / arg,
        SOURCES_LIST_D / f"{arg}.list" if not arg.endswith(".list") else None,
    ):
        if candidate and candidate.is_file() and candidate.suffix == ".list":
            return candidate
    if arg in ("sources.list", "sources", "principal"):
        return SOURCES_LIST
    sys.exit(f"✖ No se encontró el fichero .list «{arg}».")


def _cmd_convertir(arg: str) -> None:
    if arg == "todos":
        hechos = convert_all_lists()
        if hechos:
            print(f"✔ Convertidos {len(hechos)} ficheros "
                  "(los .list originales se han eliminado):")
            for f in hechos:
                print(f"   {f}")
        else:
            print("No hay ficheros .list que convertir.")
        return
    ruta = _resolve_list_file(arg)
    try:
        target = convert_list_to_sources(ruta)
        if target:
            print(f"✔ Convertido: {ruta} -> {target}")
            print(f"  Original {ruta} eliminado tras la conversión.")
        else:
            print(f"«{ruta}» no contiene entradas de repositorio; nada que convertir.")
    except (ValueError, FileExistsError) as exc:
        sys.exit(f"✖ {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gestor de repositorios APT estilo Stacer."
    )
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--activar", metavar="REPO", help="activa el repositorio cuyo URI coincida")
    g.add_argument("--desactivar", metavar="REPO", help="comenta la línea del repositorio")
    g.add_argument("--eliminar", metavar="REPO", help="elimina la línea del repositorio")
    g.add_argument("--convertir", metavar="FICHERO|todos",
                   help="convierte un fichero .list a .sources (deb822); "
                        "'todos' convierte los .list existentes")
    g.add_argument("--anadir", metavar="PPA", help="añade un repositorio (add-apt-repository)")
    g.add_argument("--repetidos", action="store_true",
                   help="muestra los repositorios activos duplicados")
    g.add_argument("--actualizar", action="store_true",
                  help="ejecuta 'apt-get update' (pide permisos de administrador)")
    g.add_argument("--recomendados", action="store_true",
                   help="muestra el catálogo de repositorios "
                        "recomendados con su estado")
    g.add_argument("--anadir-recomendado", metavar="ID",
                   help="añade un repositorio recomendado "
                        "(firefox, google-chrome, vivaldi, libreoffice)")
    g.add_argument("--quitar-recomendado", metavar="ID",
                   help="quita un repositorio recomendado "
                        "(firefox, google-chrome, vivaldi, libreoffice)")
    g.add_argument("--sin-signedby", action="store_true",
                   help="muestra las estrofas .sources a las que falta "
                        "Signed-By (el aviso «Hace falta «Signed-By»»)")
    g.add_argument("--firmar-signedby", metavar="FICHERO|todos",
                   help="añade Signed-By: a las estrofas .sources que lo "
                        "necesiten, en un fichero concreto o en todos")
    g.add_argument("--clave", metavar="RUTA",
                   help="llavero explícito para --firmar-signedby "
                        "(p. ej. /etc/apt/keyrings/vivaldi.gpg)")
    g.add_argument("--limpiar-repetidos", action="store_true",
                   help="elimina las copias sobrantes de repos duplicados")
    args = parser.parse_args()

    if args.recomendados:
        for r in recomendados():
            estado = "ya añadido" if r["presente"] else "no añadido"
            print(f"{r['id']:14s} [{estado}] {r['nombre']} — {r['desc']}")
        return

    if args.anadir_recomendado:
        rec = next((r for r in RECOMENDADOS
                    if r["id"] == args.anadir_recomendado), None)
        if rec is None:
            sys.exit(f"✖ No hay ningún recomendado llamado "
                     f"«{args.anadir_recomendado}». Usa --recomendados "
                     "para ver los ids.")
        ok, detalle = add_recomendado(rec)
        if ok:
            print(f"✔ Repositorio añadido: {rec['nombre']} "
                  "(recuerda 'sudo apt update').")
        else:
            sys.exit(f"✖ No se pudo añadir {rec['nombre']}:\n"
                     f"  {detalle or 'causa desconocida'}")
        return

    if args.quitar_recomendado:
        rec = next((r for r in RECOMENDADOS
                    if r["id"] == args.quitar_recomendado), None)
        if rec is None:
            sys.exit(f"✖ No hay ningún recomendado llamado "
                     f"«{args.quitar_recomendado}». Usa --recomendados "
                     "para ver los ids.")
        ok, detalle = remove_recomendado(rec)
        if ok:
            print(f"✔ Repositorio eliminado: {rec['nombre']} "
                  "(recuerda 'sudo apt update').")
        else:
            sys.exit(f"✖ No se pudo quitar {rec['nombre']}:\n"
                     f"  {detalle or 'causa desconocida'}")
        return

    if args.sin_signedby:
        pend = find_missing_signedby()
        if not pend:
            print("✔ Ninguna estrofa .sources necesita Signed-By.")
            return
        print(f"{len(pend)} estrofa(s) sin Signed-By:")
        for s, llavero in pend:
            if llavero is None and TRUSTED_GPG.is_file():
                destino = f"{TRUSTED_GPG} (llavero global)"
            else:
                destino = str(llavero) if llavero \
                    else "✖ no hay ninguna clave localizable"
            print(f"  {s.uri}")
            print(f"      {s.file_path}")
            print(f"      firmaría con: {destino}")
        print("Sanea con: cc-repositorios --firmar-signedby todos")
        return

    if args.firmar_signedby:
        objetivo = None
        if args.firmar_signedby != "todos":
            objetivo = Path(args.firmar_signedby)
        clave = Path(args.clave) if args.clave else None
        if clave is not None and not clave.is_file():
            sys.exit(f"✖ El llavero «{clave}» no existe.")
        hechos, omitidas = sanear_signedby(objetivo, clave)
        if hechos:
            print(f"✔ Signed-By añadido a {len(hechos)} estrofa(s):")
            for s, llavero in hechos:
                print(f"    {s.file_path.name} · {s.uri}")
                print(f"        {llavero}")
            print("Recuerda 'sudo apt update' para comprobar que apt "
                  "ya no avisa.")
        if omitidas:
            print(f"✖ Omitidas {len(omitidas)} estrofa(s):")
            for s, nota in omitidas:
                print(f"    {s.file_path.name} · {s.uri}: {nota}")
        if not hechos and not omitidas:
            print("✔ No quedaba ninguna estrofa sin Signed-By"
                  + (f" en «{args.firmar_signedby}»."
                     if objetivo else "."))
        return

    if args.repetidos:
        grupos = find_duplicates()
        if not grupos:
            print("✔ No hay repositorios activos duplicados.")
            return
        for clave, grupo in grupos.items():
            print(f"Duplicado x{len(grupo)}: {clave[1]} {clave[2]} {clave[3]}")
            for s in grupo:
                print(f"    {s.file_path}")
        return

    if args.limpiar_repetidos:
        borrados = remove_duplicates()
        if not borrados:
            print("✔ No había duplicados que eliminar.")
        else:
            print(f"✔ Eliminadas {len(borrados)} entradas duplicadas:")
            for s in borrados:
                print(f"    {s.file_path}")
        return

    if args.actualizar:
        # progreso en vivo igual que la GUI: apt escribe línea a línea;
        # los avisos de apt (W:/E:/N:) se recogen y se muestran, y los
        # repositorios que no sirvan una arquitectura se corrigen SOLos
        avisos: list[str] = []
        if not apt_update(print, avisos):
            for a in avisos:
                print(a)
            sys.exit("✖ 'apt-get update' falló.")
        print("✔ Lista de paquetes actualizada.")
        if avisos:
            print(f"{len(avisos)} aviso(s) de apt durante la actualización:")
            for a in avisos:
                print("  " + a.strip())
        corregidas, motivos = sanear_arquitecturas(avisos)
        for s, arq in corregidas:
            print(f"✔ «Architectures: {arq}» añadido a "
                  f"{s.file_path.name} ({s.uri}); a la próxima "
                  "actualización ya no avisará de la arquitectura.")
        for m in motivos:
            print(f"✖ Sin corregir: {m}")
        return

    if args.anadir:
        add_repository(args.anadir)
        print(f"✔ Repositorio añadido: {args.anadir}")
        return

    if args.convertir:
        _cmd_convertir(args.convertir)
        return

    target = args.activar or args.desactivar or args.eliminar
    if target:
        accion = ("activar" if args.activar
                  else "desactivar" if args.desactivar
                  else "eliminar")
        hechos = apply_action(accion, target)
        if not hechos:
            sys.exit(f"✖ No se encontró ningún repositorio que contenga «{target}».")
        return

    print_table(get_source_list())


if __name__ == "__main__":
    main()
