import gzip
p = "DEBIAN/../usr/share/doc/control-center/chelog_placeholder"
p = "usr/share/doc/control-center/changelog.gz"
with gzip.open(p, "rt") as f: old = f.read()
entry = """control-center (1.37-1) noble; urgency=medium

  * REBRANDING completo: Stacer GTK pasa a llamarse Control Center
    (peticion de Esteban). Nuevo paquete control-center con
    Conflicts/Replaces de stacer-gtk (la instalacion retira el
    paquete antiguo automaticamente).
  * GUI: comando control-center, titulo de ventana y de barra
    «Control Center», app-id org.aulasmentor.controlcenter.
  * CLI: los siete wrappers se renombran stacer-* -> cc-*
    (cc-limpiador, cc-servicios, cc-procesos, cc-repositorios,
    cc-desinstalador, cc-inicio, cc-redes); las opciones CLI no
    cambian.
  * Internos: /usr/lib/control-center con pasarela cc-priv y regla
    polkit org.aulasmentor.controlcenter.elevar; /usr/share/doc/
    control-center; icono y .desktop renombrados.
  * Depends: fuera la dependencia huerfana python3-pyside6|pyqt5
    (la GUI Qt se elimino en 1.21 y no habia quien la usara).

 -- Esteban Manuel Navas Martin <esteban@aulasmentor.es>  Wed, 25 Nov 2026 12:00:00 +0100

"""
with gzip.open(p, "wt") as f: f.write(entry + old)
