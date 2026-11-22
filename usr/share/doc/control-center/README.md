
# Control Center — Optimizador de sistema en Python

Reescritura en Python de [Stacer](https://github.com/QuentiumYT/Stacer), el optimizador
de código abierto para Linux escrito en C++/Qt. Este paquete reproduce su funcionalidad
con una **interfaz gráfica GTK 4** (control-center) y **comandos CLI individuales** para
cada función.

## 📦 Instalación

```bash
sudo apt install ./control-center_1.37-2_all.deb
```

El paquete instala la aplicación, sus módulos en `/usr/lib/control-center/`, la pasarela
de privilegios `cc-priv`, la regla de PolicyKit y toda la documentación
(`README.md`, `MANUAL.md`, `GUI-GTK.md` en `/usr/share/doc/control-center/`).

> **Actualización desde 1.20-2 o anteriores**: las órdenes `stacer-gui` y `stacer-py`
> ya no forman parte del paquete. Si las tenías instaladas, bórralas con:
> `sudo rm -f /usr/bin/stacer-gui /usr/bin/stacer-py /usr/share/man/man1/stacer-py.1.gz`

## 🔧 Requisitos

Todas las dependencias se instalan automáticamente con el paquete:

| Dependencia | Para qué |
|---|---|
| `python3` (≥ 3.9), `python3-gi`, `gir1.2-gtk-4.0` | La GUI GTK 4 |
| `policykit-1` | Elevación de privilegios con pkexec |
| `python3-psutil` | Panel del sistema (CPU, memoria, procesos) |
| `software-properties-common` | Añadir PPAs (add-apt-repository) |
| `python3-textual` (recomendado) | TUI textual del limpiador |

## 🖥️ Interfaz gráfica

```bash
control-center
```

Arranca en tiempo mínimo y de forma silenciosa (sin mensajes por la consola;
las acciones se reflejan en la propia interfaz). Ocho paneles en la barra lateral:

| Panel | Función |
|---|---|
| 📊 Panel del sistema | CPU, memoria, disco y red en tiempo real |
| 🧹 Limpiador | Cachés de APT, fallos, registros, basura, papelera, revisiones antiguas de snap y journal de systemd |
| 🖥️ Procesos | Listar, filtrar, ordenar y terminar procesos |
| ⚙️ Servicios | Iniciar/parar y habilitar/inhabilitar servicios systemd |
| 📦 Repositorios | Gestionar `.list` y `.sources`, PPAs, recomendados |
| 📦 Paquetes | Instalar (apt/Snap/AppImage), desinstalar y actualizar los actualizables |
| 🚀 Inicio | Programas al arranque (`~/.config/autostart`) |
| 🌐 Red | `/etc/hosts` y servidores DNS |

La guía completa de la interfaz está en `GUI-GTK.md`.

## ⌨️ Comandos CLI

Cada módulo es también un comando independiente:

```bash
cc-limpiador --cli --limpiar      # limpiar el sistema
cc-servicios ssh --accion start   # gestionar un servicio
cc-repositorios --recomendados    # catálogo de repos recomendados
cc-repositorios --sin-signedby    # estrofas .sources sin Signed-By (aviso de apt)
cc-repositorios --firmar-signedby todos   # les añade Signed-By con su clave
cc-procesos firefox               # procesos que coinciden
cc-inicio --anadir Nombre cmd     # añadir app de arranque
cc-redes hosts                    # listar /etc/hosts
cc-desinstalador --buscar texto   # buscar paquetes instalados
```

El detalle completo de cada comando está en `MANUAL.md`.

## 🔐 Privilegios

Las operaciones que requieren root (limpiar rutas del sistema, editar `/etc/hosts`,
gestionar repos, desinstalar) se elevan con **pkexec** a través de la pasarela
propia `cc-priv`, cubierta por la regla de PolicyKit
`controlcenter.policy` con `auth_admin_keep`: **una sola contraseña
por sesión**, como en el Stacer original.

## 🩺 Depuración

La GUI no escribe nada por la consola por diseño. Si algo falla:

```bash
STACER_DEBUG=1 control-center          # registro de diagnóstico por la consola
```

## ✍️ Autores

2026 **Esteban M. Navas Martín** [algodelinux@gmail.com](mailto:algodelinux@gmail.com)

## Y Licencia

Este proyecto se encuentra publicado bajo la **licencia GNU GPL version 3**.
