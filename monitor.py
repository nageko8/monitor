#!/usr/bin/env python3
"""Panel de monitoreo ligero para Linux, sin dependencias externas.

Muestrea /proc cada INTERVALO segundos, guarda un historial en memoria
y lo sirve como JSON junto con la página del panel.

Variables de entorno:
  MONITOR_HOST       dirección donde escuchar (por defecto 127.0.0.1)
  MONITOR_PORT       puerto (por defecto 8090)
  MONITOR_INTERVALO  segundos entre muestras (por defecto 2)
  MONITOR_HISTORIAL  minutos de historial en memoria (por defecto 15)
  MONITOR_CLAVE      archivo con el hash de la contraseña
                     (por defecto ~/.config/monitor/clave)

Para crear o cambiar la contraseña:  python3 monitor.py --cambiar-clave
"""

import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

HOST = os.environ.get("MONITOR_HOST", "127.0.0.1")
PORT = int(os.environ.get("MONITOR_PORT", "8090"))
INTERVALO = float(os.environ.get("MONITOR_INTERVALO", "2"))
HISTORIAL_MIN = float(os.environ.get("MONITOR_HISTORIAL", "15"))
LENTO_CADA = 10  # segundos entre consultas caras (servicios, puertos, sesiones)

RAIZ = Path(__file__).resolve().parent
PAGINA = RAIZ / "static" / "index.html"
PAGINA_LOGIN = RAIZ / "static" / "login.html"
CLAVE_ARCHIVO = Path(os.environ.get(
    "MONITOR_CLAVE", Path.home() / ".config" / "monitor" / "clave"))
SESION_HORAS = 12
MAX_FALLOS = 5         # intentos fallidos permitidos por IP...
VENTANA_FALLOS = 300   # ...en esta cantidad de segundos
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
NUCLEOS = os.cpu_count() or 1

UMBRALES = {  # (aviso, crítico)
    "cpu": (75, 90),
    "ram": (80, 92),
    "swap": (40, 75),
    "disco": (80, 90),
    "carga": (1.5 * NUCLEOS, 3 * NUCLEOS),
}


# ---------- lectura de /proc ----------

def leer_cpu():
    with open("/proc/stat") as f:
        campos = [int(x) for x in f.readline().split()[1:]]
    inactivo = campos[3] + campos[4]  # idle + iowait
    return sum(campos), inactivo, campos[4]


def leer_memoria():
    info = {}
    with open("/proc/meminfo") as f:
        for linea in f:
            clave, valor = linea.split(":", 1)
            info[clave] = int(valor.split()[0]) * 1024
    total = info["MemTotal"]
    disponible = info.get("MemAvailable", info["MemFree"])
    swap_total = info.get("SwapTotal", 0)
    swap_usado = swap_total - info.get("SwapFree", 0)
    return {
        "total": total,
        "usado": total - disponible,
        "cache": info.get("Cached", 0) + info.get("Buffers", 0),
        "swap_total": swap_total,
        "swap_usado": swap_usado,
    }


def leer_red():
    rx = tx = 0
    with open("/proc/net/dev") as f:
        for linea in list(f)[2:]:
            nombre, datos = linea.split(":", 1)
            if nombre.strip() == "lo":
                continue
            v = datos.split()
            rx += int(v[0])
            tx += int(v[8])
    return rx, tx


def leer_disco_io():
    leidos = escritos = 0
    with open("/proc/diskstats") as f:
        for linea in f:
            v = linea.split()
            nombre = v[2]
            # solo discos enteros (sda, vda, nvme0n1), no particiones
            if nombre.startswith(("loop", "ram", "sr", "dm-")):
                continue
            if not os.path.exists(f"/sys/block/{nombre}"):
                continue
            leidos += int(v[5]) * 512
            escritos += int(v[9]) * 512
    return leidos, escritos


def leer_procesos():
    procesos = {}
    for entrada in os.scandir("/proc"):
        if not entrada.name.isdigit():
            continue
        try:
            with open(f"/proc/{entrada.name}/stat") as f:
                stat = f.read()
            # el nombre va entre paréntesis y puede contener espacios
            cierre = stat.rindex(")")
            nombre = stat[stat.index("(") + 1:cierre]
            resto = stat[cierre + 2:].split()
            ticks = int(resto[11]) + int(resto[12])  # utime + stime
            rss = int(resto[21]) * PAGE_SIZE
            uid = os.stat(f"/proc/{entrada.name}").st_uid
        except (OSError, ValueError, IndexError):
            continue
        procesos[int(entrada.name)] = (nombre, ticks, rss, uid)
    return procesos


def nombre_usuario(uid, cache={}):
    if uid not in cache:
        try:
            import pwd
            cache[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            cache[uid] = str(uid)
    return cache[uid]


def ejecutar(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def leer_servicios():
    activos = []
    for linea in ejecutar(["systemctl", "list-units", "--type=service",
                           "--state=running", "--no-legend", "--plain"]).splitlines():
        if linea.strip():
            activos.append(linea.split()[0].removesuffix(".service"))
    fallidos = []
    for linea in ejecutar(["systemctl", "list-units", "--state=failed",
                           "--no-legend", "--plain"]).splitlines():
        if linea.strip():
            fallidos.append(linea.split()[0])
    return {"activos": sorted(activos), "fallidos": fallidos}


def leer_puertos():
    puertos = []
    for linea in ejecutar(["ss", "-tulnH"]).splitlines():
        v = linea.split()
        if len(v) < 5:
            continue
        local = v[4]
        direccion, _, puerto = local.rpartition(":")
        direccion = direccion.split("%")[0].strip("[]")
        if v[0] == "udp" and puerto in ("68", "546"):
            continue  # clientes DHCP: no aceptan conexiones
        publico = direccion not in ("127.0.0.1", "::1") and not direccion.startswith("127.")
        puertos.append({"proto": v[0], "direccion": direccion or "*",
                        "puerto": puerto, "publico": publico})
    vistos, unicos = set(), []
    for p in sorted(puertos, key=lambda p: (not p["publico"], int(p["puerto"] or 0))):
        clave = (p["proto"], p["direccion"], p["puerto"])
        if clave not in vistos:
            vistos.add(clave)
            unicos.append(p)
    return unicos


def leer_sesiones():
    sesiones = []
    for linea in ejecutar(["who"]).splitlines():
        v = linea.split()
        fecha = next((i for i, x in enumerate(v) if x[:4].isdigit() and "-" in x), None)
        if fecha is None or fecha < 2:
            continue
        origen = v[-1].strip("()") if v[-1].startswith("(") else "local"
        sesiones.append({"usuario": v[0], "terminal": " ".join(v[1:fecha]),
                         "origen": origen, "desde": " ".join(v[fecha:fecha + 2])})
    return sesiones


def leer_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no envía nada, solo elige la interfaz
            return s.getsockname()[0]
    except OSError:
        return "—"


def info_fija():
    modelo = "—"
    try:
        with open("/proc/cpuinfo") as f:
            for linea in f:
                if linea.startswith("model name"):
                    modelo = linea.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    so = "Linux"
    try:
        with open("/etc/os-release") as f:
            for linea in f:
                if linea.startswith("PRETTY_NAME="):
                    so = linea.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    virt = ejecutar(["systemd-detect-virt"]).strip() or "none"
    return {"host": socket.gethostname(), "so": so, "kernel": os.uname().release,
            "cpu": modelo, "nucleos": NUCLEOS, "virt": virt}


# ---------- muestreo ----------

class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.historial = deque(maxlen=max(10, int(HISTORIAL_MIN * 60 / INTERVALO)))
        self.fijo = info_fija()
        self.lento = {"servicios": {"activos": [], "fallidos": []},
                      "puertos": [], "sesiones": [], "ip": "—"}
        self.procesos_top = []
        self.ultimo_lento = 0.0
        self._prev = None

    def _muestra(self):
        ahora = time.time()
        cpu = leer_cpu()
        red = leer_red()
        dio = leer_disco_io()
        procs = leer_procesos()
        actual = {"t": ahora, "cpu": cpu, "red": red, "dio": dio, "procs": procs}
        prev, self._prev = self._prev, actual
        if prev is None:
            return None

        dt = max(ahora - prev["t"], 1e-6)
        d_total = cpu[0] - prev["cpu"][0]
        d_inactivo = cpu[1] - prev["cpu"][1]
        d_iowait = cpu[2] - prev["cpu"][2]
        cpu_pct = 100 * (1 - d_inactivo / d_total) if d_total > 0 else 0.0
        iowait_pct = 100 * d_iowait / d_total if d_total > 0 else 0.0

        mem = leer_memoria()
        disco = shutil.disk_usage("/")
        carga = os.getloadavg()

        top = []
        for pid, (nombre, ticks, rss, uid) in procs.items():
            antes = prev["procs"].get(pid)
            d_ticks = ticks - antes[1] if antes and antes[0] == nombre else 0
            top.append({"pid": pid, "nombre": nombre, "usuario": nombre_usuario(uid),
                        "cpu": round(100 * d_ticks / CLK_TCK / dt, 1), "rss": rss})
        top.sort(key=lambda p: (p["cpu"], p["rss"]), reverse=True)

        with open("/proc/uptime") as f:
            uptime = float(f.read().split()[0])

        return {
            "t": round(ahora, 3),
            "cpu": round(cpu_pct, 1),
            "iowait": round(iowait_pct, 1),
            "carga": [round(x, 2) for x in carga],
            "ram": round(100 * mem["usado"] / mem["total"], 1),
            "ram_usado": mem["usado"], "ram_total": mem["total"], "ram_cache": mem["cache"],
            "swap": round(100 * mem["swap_usado"] / mem["swap_total"], 1) if mem["swap_total"] else 0.0,
            "swap_usado": mem["swap_usado"], "swap_total": mem["swap_total"],
            "disco": round(100 * disco.used / disco.total, 1),
            "disco_usado": disco.used, "disco_total": disco.total,
            "rx": max(0, (red[0] - prev["red"][0]) / dt),
            "tx": max(0, (red[1] - prev["red"][1]) / dt),
            "lee": max(0, (dio[0] - prev["dio"][0]) / dt),
            "escribe": max(0, (dio[1] - prev["dio"][1]) / dt),
            "procesos": len(procs),
            "uptime": uptime,
        }, top[:10]

    def bucle(self):
        while True:
            inicio = time.monotonic()
            try:
                resultado = self._muestra()
                if time.time() - self.ultimo_lento >= LENTO_CADA:
                    lento = {"servicios": leer_servicios(), "puertos": leer_puertos(),
                             "sesiones": leer_sesiones(), "ip": leer_ip()}
                    self.ultimo_lento = time.time()
                else:
                    lento = None
                with self.lock:
                    if resultado:
                        muestra, top = resultado
                        self.historial.append(muestra)
                        self.procesos_top = top
                    if lento:
                        self.lento = lento
            except Exception as e:  # nunca dejar morir el hilo de muestreo
                print(f"error de muestreo: {e!r}", flush=True)
            time.sleep(max(0.1, INTERVALO - (time.monotonic() - inicio)))

    def estado(self, desde=0.0):
        with self.lock:
            historial = [m for m in self.historial if m["t"] > desde]
            ultima = self.historial[-1] if self.historial else None
            return {
                "fijo": self.fijo,
                "intervalo": INTERVALO,
                "umbrales": UMBRALES,
                "ultima": ultima,
                "historial": historial,
                "procesos": self.procesos_top,
                **self.lento,
            }


# ---------- autenticación ----------

def hash_clave(clave, sal=None):
    sal = sal or secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${sal.hex()}${h.hex()}"


def verificar_clave(clave, guardado):
    try:
        _, sal, _ = guardado.split("$")
        return hmac.compare_digest(hash_clave(clave, bytes.fromhex(sal)), guardado)
    except ValueError:
        return False


def leer_hash():
    try:
        return CLAVE_ARCHIVO.read_text().strip() or None
    except OSError:
        return None


def cambiar_clave():
    clave = getpass.getpass("Nueva contraseña: ")
    if len(clave) < 8:
        sys.exit("La contraseña debe tener al menos 8 caracteres.")
    if getpass.getpass("Repítela: ") != clave:
        sys.exit("Las contraseñas no coinciden.")
    CLAVE_ARCHIVO.parent.mkdir(parents=True, exist_ok=True)
    CLAVE_ARCHIVO.touch(mode=0o600)
    CLAVE_ARCHIVO.write_text(hash_clave(clave) + "\n")
    os.chmod(CLAVE_ARCHIVO, 0o600)
    print(f"Contraseña guardada en {CLAVE_ARCHIVO}. "
          "Reinicia el panel: systemctl --user restart monitor")


class Sesiones:
    def __init__(self):
        self.lock = threading.Lock()
        self.activas = {}   # token -> expiración
        self.fallos = {}    # ip -> deque de marcas de tiempo

    def crear(self):
        token = secrets.token_urlsafe(32)
        with self.lock:
            ahora = time.time()
            self.activas = {t: e for t, e in self.activas.items() if e > ahora}
            self.activas[token] = ahora + SESION_HORAS * 3600
        return token

    def valida(self, token):
        with self.lock:
            exp = self.activas.get(token or "")
            return exp is not None and exp > time.time()

    def cerrar(self, token):
        with self.lock:
            self.activas.pop(token or "", None)

    def bloqueada(self, ip):
        with self.lock:
            marcas = self.fallos.get(ip)
            if not marcas:
                return False
            while marcas and time.time() - marcas[0] > VENTANA_FALLOS:
                marcas.popleft()
            return len(marcas) >= MAX_FALLOS

    def fallo(self, ip):
        with self.lock:
            self.fallos.setdefault(ip, deque()).append(time.time())


# ---------- servidor HTTP ----------

monitor = Monitor()
sesiones = Sesiones()
HASH = None  # se carga en main()
COOKIE = "monitor_sesion"


class Manejador(BaseHTTPRequestHandler):
    server_version = "monitor/1.1"
    sys_version = ""

    def _enviar(self, codigo, cuerpo, tipo, extra=()):
        datos = cuerpo.encode() if isinstance(cuerpo, str) else cuerpo
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                         "form-action 'self'")
        for clave, valor in extra:
            self.send_header(clave, valor)
        self.end_headers()
        self.wfile.write(datos)

    def _redirigir(self, destino, extra=()):
        self._enviar(303, "", "text/plain", (("Location", destino), *extra))

    def _token(self):
        for parte in self.headers.get("Cookie", "").split(";"):
            nombre, _, valor = parte.strip().partition("=")
            if nombre == COOKIE:
                return valor
        return None

    def _autenticado(self):
        return HASH is None or sesiones.valida(self._token())

    def _login(self, error=""):
        html = PAGINA_LOGIN.read_text().replace("{{ERROR}}", error)
        self._enviar(401 if error else 200, html, "text/html; charset=utf-8")

    def do_GET(self):
        ruta, _, consulta = self.path.partition("?")
        if ruta == "/salud":
            return self._enviar(200, '{"ok":true}', "application/json")
        if ruta == "/login":
            return self._redirigir("/") if self._autenticado() else self._login()
        if ruta == "/salir":
            sesiones.cerrar(self._token())
            return self._redirigir("/login", (("Set-Cookie",
                f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"),))
        if not self._autenticado():
            if ruta.startswith("/api/"):
                return self._enviar(401, '{"error":"no autenticado"}', "application/json")
            return self._redirigir("/login")
        if ruta == "/":
            self._enviar(200, PAGINA.read_bytes(), "text/html; charset=utf-8")
        elif ruta == "/api/estado":
            desde = 0.0
            for par in consulta.split("&"):
                if par.startswith("desde="):
                    try:
                        desde = float(par[6:])
                    except ValueError:
                        pass
            self._enviar(200, json.dumps({**monitor.estado(desde), "auth": HASH is not None}), "application/json")
        else:
            self._enviar(404, "no encontrado", "text/plain; charset=utf-8")

    def do_POST(self):
        if self.path != "/login" or HASH is None:
            return self._enviar(404, "no encontrado", "text/plain; charset=utf-8")
        ip = self.client_address[0]
        if sesiones.bloqueada(ip):
            print(f"login bloqueado para {ip}", flush=True)
            return self._login("Demasiados intentos. Espera unos minutos.")
        largo = min(int(self.headers.get("Content-Length") or 0), 4096)
        datos = parse_qs(self.rfile.read(largo).decode(errors="replace"))
        clave = datos.get("clave", [""])[0]
        if not verificar_clave(clave, HASH):
            sesiones.fallo(ip)
            print(f"contraseña incorrecta desde {ip}", flush=True)
            time.sleep(1)  # frena los intentos automáticos
            return self._login("Contraseña incorrecta.")
        print(f"inicio de sesión desde {ip}", flush=True)
        token = sesiones.crear()
        self._redirigir("/", (("Set-Cookie",
            f"{COOKIE}={token}; Path=/; Max-Age={SESION_HORAS * 3600}; "
            "HttpOnly; SameSite=Strict"),))

    def log_message(self, formato, *args):
        pass  # silencioso: el panel consulta cada pocos segundos


def main():
    global HASH
    if "--cambiar-clave" in sys.argv:
        return cambiar_clave()
    HASH = leer_hash()
    local = HOST in ("127.0.0.1", "::1", "localhost")
    if HASH is None and not local:
        sys.exit(f"El panel escucha en {HOST}, abierto a la red, pero no hay contraseña.\n"
                 "Créala con: python3 monitor.py --cambiar-clave")
    threading.Thread(target=monitor.bucle, daemon=True).start()
    servidor = ThreadingHTTPServer((HOST, PORT), Manejador)
    print(f"Panel en http://{HOST}:{PORT} "
          f"({'con' if HASH else 'sin'} contraseña)", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
