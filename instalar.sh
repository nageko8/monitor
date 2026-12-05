#!/usr/bin/env bash
# Instalador del panel de monitoreo como servicio de usuario de systemd.
# No necesita sudo. Se puede ejecutar varias veces: cada vez regenera el servicio.
#
#   ./instalar.sh                  solo accesible desde esta máquina (127.0.0.1)
#   ./instalar.sh --red            accesible desde la red, con contraseña
#   ./instalar.sh --puerto 9000    otro puerto (por defecto 8090)
#   ./instalar.sh --desinstalar    quita el servicio
#
# Variables opcionales:
#   MONITOR_SERVICIO   nombre del servicio (por defecto "monitor")
#   MONITOR_CLAVE      archivo de la contraseña (por defecto ~/.config/monitor/clave)

set -euo pipefail

DIR="$(cd "$(dirname "$(realpath "$0")")" && pwd)"
SERVICIO="${MONITOR_SERVICIO:-monitor}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/$SERVICIO.service"
CLAVE="${MONITOR_CLAVE:-$HOME/.config/monitor/clave}"
HOST="127.0.0.1"
PUERTO="8090"
ACCION="instalar"

if [ -t 1 ]; then V=$'\e[32m'; A=$'\e[33m'; R=$'\e[31m'; N=$'\e[1m'; X=$'\e[0m'; else V= A= R= N= X=; fi
ok()    { echo "${V}✓${X} $*"; }
aviso() { echo "${A}!${X} $*"; }
error() { echo "${R}✗ $*${X}" >&2; exit 1; }

ayuda() { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }

while [ $# -gt 0 ]; do
  case "$1" in
    --red)          HOST="0.0.0.0" ;;
    --puerto)       PUERTO="${2:-}"; shift ;;
    --puerto=*)     PUERTO="${1#*=}" ;;
    --desinstalar)  ACCION="desinstalar" ;;
    -h|--ayuda|--help) ayuda ;;
    *) error "Opción desconocida: $1 (usa --ayuda)" ;;
  esac
  shift
done

[[ "$PUERTO" =~ ^[0-9]+$ ]] && [ "$PUERTO" -ge 1 ] && [ "$PUERTO" -le 65535 ] \
  || error "Puerto no válido: '$PUERTO'"

# ---------- requisitos ----------
[ "$(uname -s)" = "Linux" ] && [ -r /proc/stat ] \
  || error "Este panel solo funciona en Linux (lee /proc)."
command -v systemctl >/dev/null || error "No se encontró systemctl: este sistema no usa systemd."
systemctl --user show-environment >/dev/null 2>&1 || error \
"No se puede hablar con systemd de usuario.
  Si entraste por 'su' o 'sudo -u', inicia sesión directamente como este usuario
  (por SSH o en consola) y vuelve a ejecutar el instalador."

# ---------- desinstalar ----------
if [ "$ACCION" = "desinstalar" ]; then
  if [ -f "$UNIT" ]; then
    systemctl --user disable --now "$SERVICIO" >/dev/null 2>&1 || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    ok "Servicio '$SERVICIO' detenido y eliminado."
  else
    aviso "No hay servicio '$SERVICIO' instalado."
  fi
  if [ -f "$CLAVE" ]; then
    if [ -t 0 ]; then
      read -r -p "¿Borrar también la contraseña ($CLAVE)? [s/N] " r
      if [[ "$r" =~ ^[sS] ]]; then rm -f "$CLAVE"; ok "Contraseña borrada."; else ok "Contraseña conservada."; fi
    else
      ok "Contraseña conservada en $CLAVE."
    fi
  fi
  echo "Los archivos del programa siguen en $DIR (bórralos a mano si quieres)."
  exit 0
fi

command -v python3 >/dev/null || error "Falta python3. Instálalo (por ejemplo: sudo apt install python3)."
python3 -I -c 'import sys, hashlib; assert sys.version_info >= (3, 9); hashlib.scrypt' 2>/dev/null \
  || error "Hace falta Python 3.9 o superior con hashlib.scrypt (tienes $(python3 -V 2>&1))."
command -v ss  >/dev/null || error "Falta 'ss'. Instala iproute2 (por ejemplo: sudo apt install iproute2)."
command -v who >/dev/null || aviso "Falta 'who' (coreutils): la sección de sesiones quedará vacía."
[ -f "$DIR/monitor.py" ] && [ -f "$DIR/static/index.html" ] && [ -f "$DIR/static/login.html" ] \
  || error "Faltan archivos del panel en $DIR (monitor.py y static/)."
ok "Requisitos: $(python3 -V), systemd $(systemctl --version | awk 'NR==1{print $2}')"

# ---------- puerto libre ----------
if ss -tlnH "sport = :$PUERTO" | grep -q . && ! systemctl --user is-active --quiet "$SERVICIO"; then
  error "El puerto $PUERTO ya está en uso por otro programa. Prueba con: $0 --puerto 9000"
fi

# ---------- contraseña ----------
case "$CLAVE" in
  /tmp/*|/var/tmp/*) error "La contraseña no puede estar en $CLAVE: el servicio usa un /tmp privado y no la vería." ;;
esac
if [ "$HOST" != "127.0.0.1" ] && [ ! -s "$CLAVE" ]; then
  [ -t 0 ] || error "Para --red hace falta crear una contraseña y no hay terminal interactiva.
  Créala antes con: MONITOR_CLAVE=$CLAVE python3 $DIR/monitor.py --cambiar-clave"
  echo "${N}El panel quedará abierto a la red: crea una contraseña (mínimo 8 caracteres).${X}"
  MONITOR_CLAVE="$CLAVE" python3 -I "$DIR/monitor.py" --cambiar-clave >/dev/null
  chmod 700 "$(dirname "$CLAVE")"
  ok "Contraseña guardada en $CLAVE"
elif [ "$HOST" != "127.0.0.1" ]; then
  ok "Se usará la contraseña existente ($CLAVE)."
fi

# ---------- servicio ----------
mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<EOF
# Generado por $DIR/instalar.sh el $(date '+%F %T'). Vuelve a ejecutarlo para cambiarlo.
[Unit]
Description=Panel de monitoreo del sistema
After=network-online.target

[Service]
ExecStart=$(command -v python3) -I "$DIR/monitor.py"
Environment=MONITOR_HOST=$HOST MONITOR_PORT=$PUERTO "MONITOR_CLAVE=$CLAVE"
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
MemoryMax=80M
CPUQuota=15%

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable "$SERVICIO" >/dev/null 2>&1
systemctl --user restart "$SERVICIO"
ok "Servicio '$SERVICIO' instalado en $UNIT"

# ---------- comprobar que responde ----------
vivo=no
for _ in $(seq 1 20); do
  if python3 -I -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$PUERTO/salud', timeout=1)" 2>/dev/null; then
    vivo=si; break
  fi
  sleep 0.5
done
if [ "$vivo" != si ]; then
  journalctl --user -u "$SERVICIO" -n 15 --no-pager -o cat >&2 || true
  error "El panel no responde. Arriba están las últimas líneas de su log."
fi
ok "El panel responde."

# ---------- resumen ----------
echo
if [ "$HOST" = "127.0.0.1" ]; then
  echo "${N}Panel:${X} http://127.0.0.1:$PUERTO  (solo desde esta máquina)"
  echo "Desde otro equipo, con un túnel SSH:  ssh -L $PUERTO:localhost:$PUERTO $USER@<ip-de-esta-máquina>"
else
  IPS="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' || true)"
  echo "${N}Panel:${X}"
  for ip in ${IPS:-<ip-de-esta-máquina>}; do echo "  http://$ip:$PUERTO"; done
  echo "Cambiar la contraseña:  MONITOR_CLAVE=$CLAVE python3 $DIR/monitor.py --cambiar-clave && systemctl --user restart $SERVICIO"
fi
echo "Estado y log:  systemctl --user status $SERVICIO  ·  journalctl --user -u $SERVICIO -f"

if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || echo no)" != "yes" ]; then
  echo
  aviso "El panel se detendrá cuando cierres todas tus sesiones. Para que siga siempre:"
  echo "    sudo loginctl enable-linger $USER"
fi
