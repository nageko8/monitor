# Instalar y usar el panel de monitoreo

Esta guía sirve para instalar el panel en cualquier máquina Linux, usarlo y mantenerlo. Si quieres entender cómo funciona por dentro, lee [`COMO-LO-MONTE.md`](COMO-LO-MONTE.md).

**Resumen rápido:**
```sh
scp -r monitor usuario@maquina-nueva:~/        # 1. copiar la carpeta
ssh usuario@maquina-nueva                      # 2. entrar
cd ~/monitor && ./instalar.sh --red            # 3. instalar (pide una contraseña)
```

---

## Índice
1. [Requisitos](#1-requisitos)
2. [Llevar los archivos a la máquina nueva](#2-llevar-los-archivos-a-la-máquina-nueva)
3. [Instalación rápida](#3-instalación-rápida)
4. [Instalación manual](#4-instalación-manual)
5. [Acceder al panel](#5-acceder-al-panel)
6. [Cómo usar el panel](#6-cómo-usar-el-panel)
7. [Configuración](#7-configuración)
8. [Mantenimiento](#8-mantenimiento)
9. [Firewall (recomendado si lo abres a la red)](#9-firewall-recomendado-si-lo-abres-a-la-red)
10. [Solución de problemas](#10-solución-de-problemas)

---

## 1. Requisitos

| Requisito | Por qué | Cómo comprobarlo |
|---|---|---|
| **Linux** | El panel lee los datos de `/proc`, que solo existe en Linux. | `uname -s` debe decir `Linux` |
| **systemd** | Para que el panel arranque solo y se reinicie si falla. | `systemctl --version` |
| **Python 3.9 o superior** | Usa funciones que no existen en versiones anteriores. | `python3 -V` |
| **`ss`** (paquete `iproute2`) | Para la lista de puertos abiertos. | `ss -V` |
| **`who`** (paquete `coreutils`) | Para la lista de sesiones. Es opcional. | `who` |

No necesita librerías de Python, ni `pip`, ni permisos de administrador.

**Dónde funciona:** Debian, Ubuntu, Linux Mint, Fedora, Arch, Raspberry Pi OS, servidores en la nube (AWS, DigitalOcean, Oracle…) y máquinas virtuales de VirtualBox o VMware.

**Dónde no funciona:**
- **Windows**: solo dentro de WSL2, y con systemd activado (`[boot] systemd=true` en `/etc/wsl.conf`).
- **macOS**: no tiene `/proc`.
- **Contenedores Docker**: normalmente no tienen systemd. Puedes ejecutarlo a mano (ver la [sección 4](#4-instalación-manual)), aunque verás los datos del contenedor, no los de la máquina.

En una Debian o Ubuntu mínima, para tener todo lo necesario:
```sh
sudo apt install python3 iproute2
```

---

## 2. Llevar los archivos a la máquina nueva

Necesitas la carpeta `monitor` completa. Como mínimo:

```
monitor/
├── monitor.py
├── instalar.sh
└── static/
    ├── index.html
    └── login.html
```

Elige una forma de copiarla.

**Con `scp`** (desde la máquina donde está ahora la carpeta):
```sh
scp -r ~/workspaces/monitor usuario@ip-maquina-nueva:~/
```

**Con un archivo comprimido** (útil para un pendrive o para adjuntarlo):
```sh
tar czf monitor.tar.gz -C ~/workspaces monitor     # en el origen
tar xzf monitor.tar.gz                             # en el destino
```

**Con git** (si lo subes a un repositorio):
```sh
git clone https://github.com/<tu-usuario>/monitor.git
```

Pon la carpeta donde quieras: el instalador detecta su ubicación. Pero **no la muevas después de instalar**, porque el servicio apunta a esa ruta. Si la mueves, vuelve a ejecutar `./instalar.sh`.

Para más formas de copiar archivos (sftp, rsync, programas gráficos), consulta la sección 12 de [`COMO-LO-MONTE.md`](COMO-LO-MONTE.md#12-compartir-archivos-entre-el-host-y-la-vm).

---

## 3. Instalación rápida

Entra en la carpeta y ejecuta el instalador **con tu usuario normal, sin `sudo`**:

```sh
cd ~/monitor
./instalar.sh            # solo accesible desde esa misma máquina
# o bien
./instalar.sh --red      # accesible desde otros equipos, con contraseña
```

### Opciones

| Opción | Qué hace |
|---|---|
| *(ninguna)* | Escucha en `127.0.0.1:8090`: solo se ve desde la propia máquina o mediante un túnel SSH. |
| `--red` | Escucha en todas las interfaces y pide contraseña. Si no hay ninguna, la pide durante la instalación. |
| `--puerto N` | Usa otro puerto (por defecto, 8090). |
| `--desinstalar` | Detiene y elimina el servicio. Pregunta si borrar también la contraseña. |
| `--ayuda` | Muestra la ayuda. |

Se pueden combinar: `./instalar.sh --red --puerto 9000`.

### Qué hace el instalador
1. Comprueba los requisitos y te dice exactamente qué falta.
2. Comprueba que el puerto esté libre.
3. Con `--red`, te pide una contraseña si aún no existe (mínimo 8 caracteres, escrita dos veces).
4. Crea el servicio en `~/.config/systemd/user/monitor.service`, con límites de memoria y CPU.
5. Lo activa y lo arranca.
6. Comprueba que responde y te muestra la dirección para abrirlo.

Lo puedes ejecutar **cuantas veces quieras**, por ejemplo para cambiar el puerto o pasar de local a red: cada vez regenera el servicio sin tocar la contraseña.

### Paso final recomendado
Por defecto, los servicios de usuario se detienen cuando cierras todas tus sesiones. Para que el panel funcione siempre, ejecuta una vez (esta vez sí con `sudo`):
```sh
sudo loginctl enable-linger $USER
```
El instalador te avisa si hace falta.

---

## 4. Instalación manual

Si prefieres no usar el instalador, o el sistema no tiene systemd:

### Solo para probar (se detiene al cerrar la terminal)
```sh
python3 monitor.py                                     # http://127.0.0.1:8090
MONITOR_PORT=9000 python3 monitor.py                   # otro puerto
```

### Abierto a la red, a mano
```sh
python3 monitor.py --cambiar-clave                     # primero, la contraseña
MONITOR_HOST=0.0.0.0 python3 monitor.py
```

### Que siga corriendo al cerrar la terminal (sin systemd)
```sh
nohup python3 monitor.py > monitor.log 2>&1 &          # se detiene con: pkill -f monitor.py
# o, dentro de tmux/screen:
tmux new -s monitor 'python3 monitor.py'               # salir sin detenerlo: Ctrl+B y luego D
```
Con estos métodos, el panel no vuelve a arrancar solo si se reinicia la máquina.

### Servicio de systemd a mano
Crea `~/.config/systemd/user/monitor.service`, cambiando la ruta por la tuya:
```ini
[Unit]
Description=Panel de monitoreo del sistema
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 -I /ruta/a/monitor/monitor.py
Environment=MONITOR_HOST=127.0.0.1 MONITOR_PORT=8090
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
MemoryMax=80M
CPUQuota=15%

[Install]
WantedBy=default.target
```
Y actívalo:
```sh
systemctl --user daemon-reload
systemctl --user enable --now monitor
```

---

## 5. Acceder al panel

### Desde la propia máquina
Abre `http://127.0.0.1:8090` en su navegador.

### Desde otro equipo, instalado en modo local (sin `--red`)
Usa un túnel SSH. Es la opción más segura, porque todo viaja cifrado:
```sh
ssh -L 8090:localhost:8090 usuario@ip-de-la-máquina
```
Mientras esa conexión siga abierta, abre `http://localhost:8090` en **tu** navegador.

### Desde otro equipo, instalado con `--red`
Abre `http://ip-de-la-máquina:8090` e introduce la contraseña. El instalador te muestra la dirección exacta al terminar. Si no la recuerdas, la IP se consulta con `hostname -I`.

---

## 6. Cómo usar el panel

### Cabecera
El nombre de la máquina, el sistema, el kernel, la IP, cuánto tiempo lleva encendida y si es una máquina virtual. A la derecha:
- **En vivo / Sin conexión / En pausa**: el estado de la conexión con el servidor.
- **Pausar**: congela los datos para mirarlos con calma.
- **Tema**: cambia entre modo claro y oscuro (se recuerda la elección).
- **Salir**: cierra la sesión.

### Avisos
Una franja con lo que requiere atención: un recurso en nivel alto o crítico, o un servicio fallido. Si todo va bien, muestra "Todo en orden".

### Tarjetas de resumen
| Tarjeta | Qué mide |
|---|---|
| **CPU** | Porcentaje de uso. Debajo, el tiempo de espera de disco ("E/S en espera"): si es alto, el cuello de botella es el disco, no la CPU. |
| **Memoria** | La RAM realmente usada. No incluye la caché, que Linux libera cuando hace falta. |
| **Swap** | Memoria pasada al disco. Si sube mucho, a la máquina le falta RAM. |
| **Disco /** | Espacio ocupado en la partición principal. |
| **Carga** | Procesos esperando CPU, de media en el último minuto. Comparar con el número de núcleos: si la carga es mayor que los núcleos, hay cola. |

Cada tarjeta tiene una barra con color y texto según el nivel:
- 🟢 **Normal**
- 🟡 **Alto**
- 🔴 **Crítico**

### Gráficos
Muestran los últimos 15 minutos de CPU, memoria, red (recibido y enviado) y disco (lectura y escritura).
- **Pasa el ratón** por encima para ver la hora y el valor exacto.
- El botón **Tabla** muestra los mismos datos como tabla (las últimas 30 muestras).
- Al abrir el panel, el historial ya está cargado, aunque acabes de entrar.

### Paneles inferiores
- **Procesos**: los 10 que más CPU y memoria usan, con su PID y su usuario.
- **Sesiones**: quién está conectado y desde dónde. Las conexiones por SSH muestran su IP.
- **Puertos abiertos**: los puertos que aceptan conexiones. **Red** (en amarillo) significa que es accesible desde otros equipos; **Solo local**, que solo lo es desde la propia máquina.
- **Servicios**: los servicios de systemd activos. Los fallidos aparecen primero, en rojo.

---

## 7. Configuración

### Variables
| Variable | Valor por defecto | Qué controla |
|---|---|---|
| `MONITOR_HOST` | `127.0.0.1` | Dónde escucha (`0.0.0.0` = toda la red) |
| `MONITOR_PORT` | `8090` | Puerto |
| `MONITOR_INTERVALO` | `2` | Segundos entre muestras |
| `MONITOR_HISTORIAL` | `15` | Minutos de historial |
| `MONITOR_CLAVE` | `~/.config/monitor/clave` | Archivo con el hash de la contraseña |

**Para el puerto y el modo red**, lo más fácil es volver a ejecutar el instalador:
```sh
./instalar.sh --red --puerto 9000
```

**Para las demás variables**, crea un archivo de ajustes que el instalador no sobrescribe:
```sh
systemctl --user edit monitor
```
Se abre un editor. Escribe esto y guarda:
```ini
[Service]
Environment=MONITOR_INTERVALO=5 MONITOR_HISTORIAL=30
```
Después reinicia con `systemctl --user restart monitor`.

### Umbrales de aviso
Están al principio de `monitor.py`:
```python
UMBRALES = {  # (aviso, crítico)
    "cpu": (75, 90),
    "ram": (80, 92),
    "swap": (40, 75),
    "disco": (80, 90),
    "carga": (1.5 * NUCLEOS, 3 * NUCLEOS),
}
```
Cámbialos y reinicia el servicio.

---

## 8. Mantenimiento

### Comandos del día a día
```sh
systemctl --user status monitor        # ¿está corriendo?
systemctl --user restart monitor       # reiniciar
systemctl --user stop monitor          # detener
systemctl --user start monitor         # arrancar
journalctl --user -u monitor -f        # log en vivo (Ctrl+C para salir)
```

### Cambiar la contraseña
```sh
python3 ~/monitor/monitor.py --cambiar-clave
systemctl --user restart monitor
```
Al reiniciar se cierran todas las sesiones abiertas.

### Ver quién ha entrado
```sh
journalctl --user -u monitor | grep -E "inicio de sesión|incorrecta|bloqueado"
```

### Actualizar a una versión nueva
1. Copia encima los archivos nuevos (`monitor.py` y `static/`).
2. `systemctl --user restart monitor`

### Desinstalar
```sh
./instalar.sh --desinstalar
rm -rf ~/monitor                      # si además quieres borrar el programa
```

---

## 9. Firewall (recomendado si lo abres a la red)

La contraseña protege el panel, pero conviene que solo puedan conectarse los equipos que tú quieras. Con `ufw` (Debian y Ubuntu):

```sh
sudo apt install ufw
sudo ufw allow OpenSSH                                   # ¡primero esto, o perderás el acceso SSH!
sudo ufw allow from 192.168.1.50 to any port 8090        # solo tu equipo (cambia la IP)
sudo ufw enable
sudo ufw status
```

**Importante:** la conexión al panel es HTTP, sin cifrar. En redes que no controlas (universidad, trabajo, wifi pública), instálalo en modo local y entra por túnel SSH (ver la [sección 5](#5-acceder-al-panel)).

---

## 10. Solución de problemas

**"No carga desde otro equipo".**
- Si lo instalaste sin `--red`, solo escucha en local: usa el túnel SSH o reinstala con `./instalar.sh --red`.
- Comprueba que estás usando la IP correcta (`hostname -I` en la máquina).
- Si hay firewall, abre el puerto (ver la [sección 9](#9-firewall-recomendado-si-lo-abres-a-la-red)).
- En una máquina virtual con red "NAT", el host no puede llegar a la VM. Usa red "Adaptador puente" o configura un reenvío de puertos en VirtualBox.

**"El puerto 8090 ya está en uso".**
Otro programa lo ocupa. Usa otro puerto: `./instalar.sh --puerto 9000`. Para saber qué programa es: `ss -tlnp | grep 8090`.

**"El panel no responde" al instalar, o el servicio no arranca.**
Mira el log: `journalctl --user -u monitor -n 30`. El instalador ya muestra las últimas líneas cuando falla.

**"El panel escucha en 0.0.0.0, abierto a la red, pero no hay contraseña".**
Es una protección: no arranca abierto a la red sin contraseña. Créala con `python3 monitor.py --cambiar-clave` y reinicia.

**"Demasiados intentos. Espera unos minutos".**
Hubo 5 contraseñas incorrectas en 5 minutos desde esa IP. Espera 5 minutos, o reinicia el servicio para desbloquear al momento.

**El panel se detiene al cerrar la sesión SSH.**
Falta el linger: `sudo loginctl enable-linger $USER`.

**"No se puede hablar con systemd de usuario".**
Pasa al cambiar de usuario con `su` o `sudo -u`. Entra directamente como ese usuario (por SSH o en consola) y repite la instalación.

**"Hace falta Python 3.9 o superior".**
Actualiza Python o el sistema. Debian 11+, Ubuntu 22.04+ y Fedora 34+ ya traen una versión válida.

**El panel se ve, pero los gráficos están vacíos.**
Espera unos segundos: hacen falta al menos dos muestras para dibujar una línea. Si siguen vacíos, recarga la página.

**"Sin conexión" en la cabecera.**
El servidor no responde: puede que se haya detenido o que hayas perdido la red. Comprueba `systemctl --user status monitor`. La página se reconecta sola cuando vuelve.
