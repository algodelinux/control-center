# Empaquetado fuente Debian / PPA

Este repositorio es un **paquete fuente Debian 3.0 (native)**.

## Estructura

```
├── debian/
│   ├── changelog          # historial de versiones (formato Debian)
│   ├── control            # metadatos Source + Package binario
│   ├── copyright          # licencia GPL-3+
│   ├── docs               # documentos que se instalan en /usr/share/doc/control-center/
│   ├── rules              # reglas debhelper (ejecutable)
│   ├── postinst           # script tras instalar
│   ├── prerm              # script antes de desinstalar
│   └── source/format      # "3.0 (native)"
├── usr/                   # archivos a instalar (binarios, libs, iconos, .desktop, polkit)
├── MANUAL.md
├── README.md
├── GUI-GTK.md
└── LICENSE
```

## Construir el paquete fuente + binario

```bash
# Instalar dependencias de construcción
sudo apt build-dep .
# o manualmente:
sudo apt install debhelper-compat python3 dpkg-dev

# Construir (sin firmar)
dpkg-buildpackage -us -uc -b        # solo el binario .deb
dpkg-buildpackage -us -uc           # fuente + binario (para PPA)

# Verificar con lintian
lintian ../control-center_1.37-2_amd64.changes
```

## Subir a un PPA de Launchpad

```bash
# 1. Tener clave GPG y subirla a keyserver.ubuntu.com
# 2. Configurar dput para el PPA en ~/.dput.cf:
#    [ppa-tu-nombre]
#    fqdn = ppa.launchpadcontent.net
#    method = ftp
#    incoming = ~tu-usuario/ubuntu/ppa-nombre/
#    login = anonymous
#
# 3. Subir el .changes (firma con tu clave GPG)
dput ppa:tu-usuario/ppa-nombre ../control-center_1.37-2_source.changes
```

Launchpad compilará el paquete para todas las series de Ubuntu que tengas habilitadas en el PPA.

## Notas

- La versión `1.37-2` con distribución `noble` en `debian/changelog` indica Ubuntu 24.04.
- Para otras series (jammy, oracular...), cambia la distribución en el changelog o usa `dch`.
- El paquete es `Architecture: all` (Python puro, sin binarios nativos).
