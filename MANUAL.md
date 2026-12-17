
# Manual de Control Center

Este manual cubre la instalación, la interfaz gráfica GTK 4, cada módulo por CLI
y la resolución de problemas. Solo lo que necesitas para usarlo.

## 1. Instalación

### Desde el PPA (recomendado)

```bash
sudo add-apt-repository ppa:algodelinux/ppa
sudo apt update
sudo apt install control-center
```

### Desde el paquete .deb local

```bash
sudo apt install ./control-center_1.38-4_all.deb
```

| Requisito | Detalle |
|---|---|
| Sistema | Linux con APT (Ubuntu 24.04 de referencia) |
| Python | 3.9 o superior |
| Escritorio | GNOME o XFCE (GTK 4); funciona en Wayland y X11 |
| Terminal | Cualquiera, para los comandos CLI |

## 2. La interfaz gráfica (control-center)

```bash
control-center
```

Arranque silencioso (sin salida por consola) con once paneles en la barra
lateral: Panel del sistema, Limpiador, Procesos, Servicios, Repositorios,
Paquetes, Inicio, **Discos**, Red, Manual de usuario y Acerca de. La guía panel a panel,
con cada botón explicado, está en
`GUI-GTK.md` dentro de este mismo directorio de documentación.

La barra de título es azul oscura con la ventana enfocada y clara sin el foco;
minimizar, maximizar y cerrar son tres círculos de color estilo mac (amarillo,
verde y rojo). Si usas un método de entrada y los acentos fallan en
X11, prueba `STACER_NO_IM=1 control-center`.

## 3. Privilegios

Las acciones que necesitan permisos de administrador se agrupan para pedirte
**una sola contraseña por sesión**, aunque cambies de panel.

Los errores reales del sistema (por ejemplo, un PPA que no existe) se muestran
en la propia interfaz, en la etiqueta ámbar de análisis.

## 4. Referencia CLI

### cc-limpiador

| Orden | Qué hace |
|---|---|
| `cc-limpiador` | TUI textual del limpiador (requiere python3-textual) |
| `cc-limpiador --cli` | Escaneo en modo texto |
| `cc-limpiador --cli --limpiar` | Limpia lo encontrado (pide confirmación) |

Categorías escaneadas: caché de paquetes APT, informes de fallos, registros de
aplicaciones, caché de aplicaciones, papelera, revisiones antiguas de snap y
journal de systemd (se recorta a los últimos 7 días).

### cc-servicios

```bash
cc-servicios                # tabla de todos los servicios
cc-servicios ssh --accion enable    # enable | disable | start | stop
```

### cc-procesos

| Opción | Qué hace |
|---|---|
| `filtro` | Filtra por nombre de proceso (admite regex) |
| `--todos` | Incluye los procesos del kernel |
| `--orden cpu\|memoria\|pid` | Orden de la tabla (por defecto cpu) |
| `--matar PID` | Termina el proceso (SIGTERM) |
| `--forzar` | Con --matar, usa kill -9 |

### cc-repositorios

| Opción | Qué hace |
|---|---|
| (sin argumentos) | Lista los repos activos de APT |
| `--activar URI` | Descomenta el repositorio cuyo URI coincida |
| `--desactivar URI` | Comenta la línea del repositorio |
| `--eliminar URI` | Elimina la línea del repositorio |
| `--anadir PPA` | Añade un repositorio o PPA (add-apt-repository) |
| `--convertir FICHERO\|todos` | Convierte `.list` en deb822 `.sources` |
| `--repetidos` | Detecta repos repetidos |
| `--limpiar-repetidos` | Elimina los repos repetidos |
| `--actualizar` | apt update tras los cambios; muestra los avisos de apt (claves débiles, fallos) y corrige solos los de arquitectura («no admite la arquitectura i386» → añade `Architectures:` a la estrofa) |
| `--recomendados` | Catálogo de repos recomendados (Firefox, Chrome, Vivaldi, LibreOffice) |
| `--anadir-recomendado ID` | Instala el repositorio recomendado indicado |
| `--quitar-recomendado ID` | Quita el repositorio recomendado indicado |
| `--sin-signedby` | Muestra las estrofas `.sources` a las que falta `Signed-By:` (el aviso de apt «Hace falta «Signed-By»») y la clave con que se firmarían |
| `--firmar-signedby FICHERO\|todos` | Añade `Signed-By:` a esas estrofas (la clave detectada por nombre, o `/etc/apt/trusted.gpg` como último recurso) |
| `--clave RUTA` | Con `--firmar-signedby`, fuerza un llavero concreto (p. ej. `/etc/apt/keyrings/vivaldi.gpg`) |

### cc-desinstalador

| Opción | Qué hace |
|---|---|
| `filtro` | Filtra por nombre (contiene) |
| `--snap` | Lista paquetes snap |
| `--buscar TEXTO` | Busca paquetes en los archivos de APT |
| `--instalar PAQ1,PAQ2` | Instala paquetes apt |
| `--desinstalar PAQ1,PAQ2` | Desinstala paquetes apt |
| `--buscar-snap TEXTO` | Busca en la tienda Snap |
| `--instalar-snap PAQ` | Instala un snap |
| `--desinstalar-snap PAQ` | Desinstala un snap |
| `--instalar-appimage FICHERO` | Instala un AppImage (ver §5) |
| `--mejorables` | Lista los paquetes con versión nueva disponible (`apt list --upgradable`, sin permisos) |
| `--mejorar` | Actualiza todos los actualizables (`apt-get upgrade`, pide permisos una vez) |

### cc-inicio

Gestiona `~/.config/autostart`:

| Opción | Qué hace |
|---|---|
| (sin argumentos) | Lista las aplicaciones de arranque |
| `--activar APP` | Habilita la aplicación |
| `--desactivar APP` | Inhabilita la aplicación |
| `--eliminar APP` | Borra la entrada `.desktop` |
| `--anadir NOMBRE COMANDO` | Crea una nueva entrada |

### cc-discos

Dispositivos de bloque y puntos de montaje:

| Orden | Qué hace |
|---|---|
| `cc-discos` | Tabla de discos, montajes, sistema de ficheros y espacio usado/libre |
| `cc-discos --trim sda2` | Ejecuta `fstrim -v` (TRIM) en el punto de montaje del dispositivo indicado (SSD) |
| `cc-discos --expulsar sdb` | Desmonta y expulsa la unidad extraíble indicada (USB) |

En la GUI, el panel **Discos** muestra la misma tabla con botones **«TRIM
seleccionado…»** (para SSDs que lo soportan, marcada con ✂ TRIM) y
**«Expulsar seleccionado…»** para unidades USB montadas.

### cc-redes

Subcomandos para `/etc/hosts` y las DNS:

| Orden | Qué hace |
|---|---|
| `cc-redes hosts` | Lista /etc/hosts con estado ✔ Activa / ✖ Inactiva |
| `cc-redes dns` | Muestra los servidores DNS de resolv.conf |
| `add-host IP nombres... [--nota T]` | Añade una entrada |
| `edit-host IP nombres... [--nota T]` | Edita la primera entrada con esa IP |
| `del-host IP` | Borra la primera entrada con esa IP |
| `off-host IP` | Comenta la entrada (pasa a Inactiva) |
| `on-host IP` | Descomenta la entrada (pasa a Activa) |
| `set-dns 1.1.1.1 8.8.8.8` | Sustituye los nameserver |

## 5. Los AppImage

Instalar un AppImage no requiere root: queda en `~/Applications` y aparece en
el menú de aplicaciones. En la GUI, el
panel Paquetes incluye un selector de ficheros múltiple con filtro `*.AppImage`.

## 6. Resolución de problemas

| Problema | Solución |
|---|---|
| No aparece el diálogo de pkexec | Comprueba PolicyKit (`which pkexec`) y ejecuta la GUI desde una terminal dentro del escritorio, no por SSH |
| La GUI no dice nada al fallar | Ejecuta `STACER_DEBUG=1 control-center` |
| Acentos/Ñ no funcionan en X11 | `STACER_NO_IM=1 control-center` (relanza con método de entrada simple) |
| La TUI textual del limpiador no arranca | `sudo apt install python3-textual` o usa `cc-limpiador --cli` |
| Un PPA recomendado falla al añadirse | Asegúrate de que software-properties-common está instalado; la orden necesita Internet |
| apt avisa «Hace falta «Signed-By»» | `cc-repositorios --sin-signedby` para ver las estrofas afectadas y `cc-repositorios --firmar-signedby todos` (o el botón *Sanear Signed-By…* de la GUI) para sanearlas |

## 7. Desinstalación del paquete

```bash
sudo apt remove control-center && sudo apt autoremove
```

El borrado es limpio: sale todo lo que instaló el paquete y tu configuración
personal (`~/.config`) no se toca.

## 8. Empaquetado fuente y PPA

El repositorio es un **paquete fuente Debian 3.0 (native)**. La estructura
`debian/` contiene `control`, `changelog`, `copyright`, `rules` (debhelper 13),
`docs`, `source/format` y los scripts `postinst`/`prerm`; los archivos a instalar
viven en `usr/`.

### Construir el paquete

```bash
git clone https://github.com/algodelinux/control-center.git
cd control-center
sudo apt install debhelper-compat dpkg-dev dput

dpkg-buildpackage -us -uc
# Genera: control-center_1.37-2.dsc, .tar.xz, _all.deb y _source.changes

lintian ../control-center_1.37-2_source.changes   # verificación de calidad
```

### Subir al PPA de Launchpad

```bash
# Configurar dput en ~/.dput.cf:
#   [ppa-algodelinux]
#   fqdn = ppa.launchpadcontent.net
#   method = ftp
#   incoming = ~algodelinux/ubuntu/ppa/
#   login = anonymous

dput ppa:algodelinux/ppa ../control-center_1.37-2_source.changes
```

Launchpad compila el paquete para todas las series de Ubuntu habilitadas en el
PPA. La guía ampliada está en `PAQUETADO.md` (raíz del repositorio).
