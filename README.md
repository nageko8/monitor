# monitor

Panel de monitoreo en tiempo real para Linux. Es un solo archivo de Python, sin dependencias externas, y usa unos 20 MB de RAM.

Lee los datos directamente de `/proc` cada 2 segundos y guarda en memoria los últimos 15 minutos de historial.

## Documentación

- **[INSTALAR.md](INSTALAR.md)**: cómo instalarlo en otra máquina, usarlo, configurarlo y resolver problemas.
- **[COMO-LO-MONTE.md](COMO-LO-MONTE.md)**: cómo está construido por dentro, paso a paso.

Instalación rápida: copia la carpeta y ejecuta `./instalar.sh` (solo local) o `./instalar.sh --red` (con contraseña).

## Qué muestra

- CPU, memoria, swap, disco y carga, con avisos al pasar ciertos umbrales.
- Gráficos de CPU, memoria, red y disco, con tooltip al pasar el ratón y vista de tabla.
- Los procesos que más usan CPU y memoria.
- Las sesiones abiertas (SSH y locales).
- Los puertos abiertos, marcando cuáles están expuestos a la red.
- Los servicios de systemd que están activos y los que fallaron.

## Uso

```sh
python3 monitor.py                  # http://127.0.0.1:8090
MONITOR_PORT=9000 python3 monitor.py
```

| Variable | Valor por defecto | Qué controla |
|---|---|---|
| `MONITOR_HOST` | `127.0.0.1` | Dirección donde escucha |
| `MONITOR_PORT` | `8090` | Puerto |
| `MONITOR_INTERVALO` | `2` | Segundos entre muestras |
| `MONITOR_HISTORIAL` | `15` | Minutos de historial en memoria |

## Servicio

Se instala como servicio de usuario de systemd en `~/.config/systemd/user/monitor.service`:

```sh
systemctl --user status monitor
systemctl --user restart monitor
journalctl --user -u monitor
sudo loginctl enable-linger $USER   # para que siga corriendo sin sesión abierta
```

## Acceso desde la red

El servicio escucha en `0.0.0.0:8090` y pide contraseña. La contraseña no se guarda en texto plano: se guarda su hash scrypt en `~/.config/monitor/clave`, con permisos 600.

```sh
python3 monitor.py --cambiar-clave   # crear o cambiar la contraseña
systemctl --user restart monitor
```

- Las sesiones duran 12 horas (cookie `HttpOnly` y `SameSite=Strict`).
- Tras 5 intentos fallidos en 5 minutos, esa IP queda bloqueada temporalmente.
- Si el panel escucha en la red y no hay contraseña, se niega a arrancar.
- Los inicios de sesión y los intentos fallidos se ven con `journalctl --user -u monitor`.
- La conexión es HTTP sin cifrar: úsalo solo en una red de confianza. Para redes compartidas, usa un túnel SSH (`ssh -L 8090:localhost:8090 ...`).
