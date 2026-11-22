# Guía de la interfaz gráfica — Control Center

Referencia panel a panel de la GUI GTK 4 (`control-center`), pensada para GNOME y
XFCE. Todo es 100 % local: sin telemetría, sin cuentas, sin red salvo las
acciones que por naturaleza la necesitan (instalar paquetes, apt update).

## Conceptos comunes

- **Arranque silencioso**: la GUI no escribe nada por consola. Para diagnóstico,
  `STACER_DEBUG=1 control-center`.
- **Elevación de privilegios**: toda orden que necesita root se ejecuta vía
  guion y la pasarela `cc-priv`, cubierta por la regla polkit propia con
  `auth_admin_keep`; una sola contraseña por sesión.
- **Etiqueta ámbar de análisis**: la línea `.analisis` bajo cada tabla muestra
  el progreso y el resultado de la última acción; los errores del sistema se
  muestran ahí tal cual.
- **Barra de título**: azul oscura cuando la ventana tiene el foco, clara y
  apagada cuando lo pierde (estado `:backdrop` de GTK 4). Desde 1.36 los
  botones de minimizar, maximizar y cerrar son tres círculos de color
  estilo mac (amarillo, verde y rojo): el símbolo aparece al pasar el
  ratón por encima.
- **Acerca de**: la última herramienta del lateral izquierdo (ℹ️ Acerca
  de) es una página con el autor y la versión instalada (leída del
  changelog del paquete, así nunca se queda vieja); por terminal,
  `control-center --version`. El botón de la barra de título desapareció
  en 1.25: en algunos escritorios su diálogo AboutDialog no llegaba a
  verse al pulsarlo.
- **Manual de usuario (📖)**: penúltima página del lateral izquierdo
  (desde 1.32) muestra el manual que incluye el paquete
  (`/usr/share/doc/control-center/MANUAL.md`) dentro de la propia ventana,
  con formato enriquecido (desde 1.33: cabeceras por tamaño y color,
  bloques de código con fondo, tablas alineadas en monoespaciada,
  citas en cursiva gris, `código` y **negrita**) y un buscador que
  salta de coincidencia en coincidencia (pulsa Intro o «Buscar»;
  vuelve al principio al agotarlas).
- **Colores de estado**: verde (`✔`) significa activo/OK y rojo (`✖`)
  inactivo o error, igual en Servicios, Repositorios y Red.

## 📊 Panel del sistema

Gráficas en tiempo real (una muestra por segundo) de CPU, memoria, disco y
red, más un resumen del equipo (nombre, sistema, kernel, CPU y núcleos).
Se actualiza solo; no requiere permisos.

## 🧹 Limpiador

1. **Analizar** escanea siete categorías:

   | Categoría | Qué incluye |
   |---|---|
   | Caché de paquetes | `/var/cache/apt` |
   | Informes de fallos | `/var/crash` |
   | Registros de aplicaciones | logs y datos de apps en tu carpeta personal |
   | Caché de aplicaciones | `~/.cache` |
   | Papelera | `~/.local/share/Trash` |
   | Revisiones antiguas de snap | revisiones desactivadas de snaps instalados |
   | Journal de systemd | se recorta con `journalctl --vacuum-time=7d`; la estimación solo cuenta los ficheros con más de 7 días sin escritura (lo que el vacuum puede borrar de verdad), y lo liberado real se mide antes y después |

2. Marca las categorías deseadas y pulsa **Limpiar seleccionado…**.
3. `analisis` muestra el espacio liberado, medido antes y después.

Las dos categorías de snap y journal limpian mediante órdenes del sistema
(`snap remove --revision` sobre las revisiones antiguas, vacuum de journalctl),
nunca borrando rutas a mano.

## 🖥️ Procesos

Monitor en vivo (se refresca cada 2 segundos). Tabla de procesos ordenada
por CPU (también memoria y PID), con filtro de texto o regex. **Terminar
proceso…** termina el PID seleccionado; la casilla **Forzar (kill -9)** es el
modo sin piedad. Terminar procesos ajenos se eleva con pkexec.

## ⚙️ Servicios

Tabla de servicios systemd con columnas de estado: **✔ Activo** verde o
**✖ Inactivo** rojo, e igual para habilitado en el arranque. Botones por
servicio: *Iniciar/Parar*, *Activar en arranque*, *Desactivar del arranque*.
**Analizar y desactivar caídos…** detecta servicios fallidos y ofrece
deshabilitarlos en lote.

## 📦 Repositorios

Tabla de repositorios APT con su estado. Los repos con formato antiguo `.list`
se pueden convertir a deb822 `.sources` con **Convertir todos los .list a
.sources…**. Botones en rejilla de 3 columnas:

- **Activar / Desactivar** un repositorio (comentar o descomentar).
- **Añadir…** un PPA o repositorio completo.
- **Editar…** modifica la entrada seleccionada (URL, distribución,
  componentes… y el nuevo campo **Arquitecturas**: espacio para declarar
  arquitecturas separadas por comas, `amd64` a secas, vacío para ninguna
  declarada). Dejar el campo vacío elimina la restricción `Architectures:`
  (y en `.list` la opción `arch=`), con lo que apt vuelve a admitir
  cualquier arquitectura del sistema; el resto de opciones del repositorio,
  como `signed-by=`, se conservan intactas.
- **Eliminar…** la entrada seleccionada.
- **Quitar repetidos…** detecta y elimina entradas duplicadas.
- **Sanear Signed-By…** añade `Signed-By:` directamente, sin pedir
  confirmación, a las estrofas `.sources` que no lo declaran (el aviso de
  apt «Hace falta «Signed-By»», típico de repos convertidos o PPAs
  antiguos). Usa la clave detectada por nombre en los directorios de
  llaveros o, si no aparece ninguna, el llavero global
  `/etc/apt/trusted.gpg` donde la clave ya vive. La operación no cambia qué
  claves acepta apt, solo lo explicita, y silencia el aviso; por eso es
  segura sin diálogo previo.
- Buscador de software: filtro con placeholder *Buscar en los repositorios*.

El botón «Actualizar lista» que vivía en esta rejilla desapareció en
1.34: las listas se actualizan desde la pestaña **Actualizar** del
panel Paquetes, o por consola con `cc-repositorios --actualizar`.
La tabla de repositorios se recarga sola al abrir el panel.

**Recomendados…** abre un catálogo en línea con repos listos para añadir:
Firefox (PPA de Mozilla), Google Chrome, Vivaldi (con clave del repo en
`/etc/apt/keyrings/*.asc`) y LibreOffice (PPA oficial). Cada tarjeta muestra si
el repo ya está presente y permite añadirlo o quitarlo; la lista también está
disponible por CLI (`cc-repositorios --recomendados`).

## 📦 Paquetes

Tres modos — **Instalar**, **Desinstalar** y **Actualizar** — en el selector
superior; «Instalar» tiene una sub-pestaña por origen:

| Pestaña | Qué permite |
|---|---|
| Repositorios (apt) | Buscar en los archivos de APT e instalar paquetes apt |
| Snap | Buscar en la tienda Snap e instalar snaps |
| AppImage | Elegir AppImage(s) del disco con un selector múltiple |

El instalador de AppImage copia el fichero a `~/Applications`, le da permiso de
ejecución y crea el lanzador `.desktop`, todo **sin root**. La pestaña
**Desinstalar** busca entre lo instalado (apt y snap) y desinstala lo
seleccionado. La pestaña **Actualizar** tiene dos botones: **Actualizar
listas** (`apt-get update`, una elevación), que al terminar rellena sola
el listado de paquetes actualizables de la misma pestaña, y **Actualizar
paquetes** (`apt-get upgrade` en una sola elevación, con confirmación previa
y el avance de apt en vivo en la etiqueta ámbar); el listado también
puede leerse por consola con
`cc-desinstalador --mejorables` y `cc-desinstalador --mejorar`.

**Avisos de apt** (1.27): al «Actualizar listas» de la pestaña Actualizar
de Paquetes (desde 1.34 es el único botón de la GUI), los avisos de apt —claves débiles (W:), repositorios que fallan
(E:)— se muestran en un cuadro al terminar. Los avisos «no admite la
arquitectura i386» se corrigen solos: la estrofa `.sources` del repositorio
recibe `Architectures: amd64` en una única elevación agrupada, y a la
siguiente actualización el aviso ya no aparece. El resto de avisos solo se
muestran (p. ej. una clave rsa1024 hay que cambiarla en el repositorio, no
aquí). Por consola, `cc-repositorios --actualizar` hace lo mismo: los
avisos salen en pantalla y las arquitecturas se corrigen en la misma pasada.

En las tres pestañas, la barra de botones va dentro de un marco y las
opciones de arriba van dentro de una cabecera con fondo de color (1.26),
separada de las listas de resultados.

## 🚀 Inicio

Lista de aplicaciones de arranque con su estado (✔ habilitada verde /
✖ inhabilitada roja). Botones: *Activar*, *Desactivar*, *Añadir entrada…* y
*Eliminar…* (sobre la selección). *Actualizar lista* recarga la tabla. Los
cambios se aplican al momento sobre los ficheros `.desktop` de
`~/.config/autostart`.

## 🌐 Red

Gestión de `/etc/hosts` y las DNS:

- Tabla de entradas de hosts con estado **✔ Activa** (verde) o
  **✖ Inactiva** (rojo, línea comentada).
- *Activar* / *Desactivar* conmutan la entrada comentando su línea.
- *Añadir…* crea entradas nuevas (IP, nombres y nota opcional); *Editar…*
  y *Eliminar…* trabajan sobre la selección; *Actualizar lista* recarga la
  tabla; *Guardar cambios* / *Descartar cambios* cierran el editor en línea.
- Editor de servidores DNS: lista y **Guardar DNS** reescribe resolv.conf
  (requiere la contraseña de administrador).
