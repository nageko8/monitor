# Cómo se montó el panel de monitoreo

Este documento explica paso a paso cómo se construyó el panel de `~/workspaces/monitor`: qué hace cada pieza, por qué se hizo así, los problemas que aparecieron y cómo se resolvieron. Para una guía rápida de uso, consulta el `README.md`.

---

## Índice

1. [Resumen y arquitectura](#1-resumen-y-arquitectura)
2. [Decisiones de diseño](#2-decisiones-de-diseño)
3. [Paso 1: Reconocimiento de la máquina](#3-paso-1-reconocimiento-de-la-máquina)
4. [Paso 2: Leer los datos del sistema desde /proc](#4-paso-2-leer-los-datos-del-sistema-desde-proc)
5. [Paso 3: El muestreo en segundo plano](#5-paso-3-el-muestreo-en-segundo-plano)
6. [Paso 4: El servidor HTTP](#6-paso-4-el-servidor-http)
7. [Paso 5: La página web](#7-paso-5-la-página-web)
8. [Paso 6: El servicio de systemd](#8-paso-6-el-servicio-de-systemd)
9. [Paso 7: La contraseña y las sesiones](#9-paso-7-la-contraseña-y-las-sesiones)
10. [Paso 8: Las pruebas](#10-paso-8-las-pruebas)
11. [Problemas encontrados y cómo se resolvieron](#11-problemas-encontrados-y-cómo-se-resolvieron)
12. [Compartir archivos entre el host y la VM](#12-compartir-archivos-entre-el-host-y-la-vm)
13. [Limitaciones y mejoras posibles](#13-limitaciones-y-mejoras-posibles)

---

## 1. Resumen y arquitectura

El panel tiene dos piezas:

- **Un servidor en Python** (`monitor.py`) que lee el estado de la máquina cada 2 segundos, guarda los últimos 15 minutos en memoria y los ofrece en formato JSON.
- **Una página web** (`static/index.html`) que pide esos datos cada 2 segundos y los dibuja como tarjetas, gráficos y tablas.

```
 ┌──────────────────────┐        HTTP :8090        ┌──────────────────────────────┐
 │  Navegador (host)    │ ───── GET /api/estado ──►│  monitor.py                  │
 │  index.html + JS     │ ◄──────── JSON ──────────│                              │
 │  gráficos SVG        │                          │  hilo de muestreo (cada 2 s) │
 └──────────────────────┘                          │    │                         │
                                                   │    ├─► /proc/stat, meminfo…  │
                                                   │    └─► systemctl, ss, who    │
                                                   │        (cada 10 s)           │
                                                   └──────────────────────────────┘
```

### Archivos

```
~/workspaces/monitor/
├── monitor.py            ← servidor: muestreo, API, sesiones
├── static/
│   ├── index.html        ← el panel (HTML + CSS + JavaScript en un solo archivo)
│   └── login.html        ← la pantalla de inicio de sesión
├── README.md             ← guía corta de uso
└── COMO-LO-MONTE.md      ← este documento

~/.config/systemd/user/monitor.service   ← el servicio que lo mantiene corriendo
~/.config/monitor/clave                  ← el hash de la contraseña (permisos 600)
```

---

## 2. Decisiones de diseño

| Decisión | Por qué |
|---|---|
| **Solo la librería estándar de Python** | La máquina no tiene Flask ni otras librerías instaladas, y así no hace falta `pip`, entornos virtuales ni dependencias que actualizar. Basta con copiar el archivo y ejecutarlo. |
| **Leer `/proc` directamente** en vez de usar `psutil` | `psutil` es una librería externa. `/proc` ya da todo lo necesario y se entiende bien qué se está midiendo. |
| **Gráficos en SVG dibujados a mano**, sin Chart.js ni librerías similares | La página no depende de internet (no carga nada de un CDN), pesa unos 25 KB y se controla cada detalle visual. |
| **Ligero y con límites** | La VM tiene 1 núcleo y 2 GB de RAM. El panel no debe ser lo que la sature: usa unos 20 MB y systemd le impide pasar de 80 MB o del 15 % de CPU. |
| **Escucha en local por defecto** | El panel muestra información sensible (procesos, puertos, IPs de quien se conecta). Abrirlo a la red es una decisión explícita. |
| **Contraseña obligatoria si se abre a la red** | El servidor se niega a arrancar en `0.0.0.0` si no hay contraseña configurada. Así se evita exponerlo por descuido. |

---

## 3. Paso 1: Reconocimiento de la máquina

Antes de escribir código se comprobó qué había disponible, porque eso condicionaba el diseño:

```sh
python3 -c "import flask"                 # → ModuleNotFoundError: no hay Flask
journalctl -u ssh | wc -l                 # → 0: el usuario no puede leer los logs de SSH
ls /sys/class/thermal                     # → solo cooling_device: la VM no expone temperatura
loginctl show-user waav -p Linger         # → Linger=no
```

Conclusiones:

- **Sin Flask**: se usaría `http.server` de la librería estándar.
- **Sin logs de SSH**: no se incluyó la sección de intentos fallidos. Leer esos logs requiere estar en el grupo `adm`.
- **Sin sensores**: no se muestra temperatura. En una VM no tiene sentido.
- **Sin "linger"**: los servicios de usuario se detienen al cerrar todas las sesiones. Hay que activarlo con `sudo` (ver el paso 6).

---

## 4. Paso 2: Leer los datos del sistema desde /proc

En Linux, `/proc` es un sistema de archivos virtual: no ocupa espacio en disco. El kernel genera su contenido en el momento en que se lee, y ahí publica el estado del sistema como texto.

### Fuentes de datos

| Dato | Archivo o comando | Función en `monitor.py` |
|---|---|---|
| CPU | `/proc/stat` | `leer_cpu()` |
| Memoria y swap | `/proc/meminfo` | `leer_memoria()` |
| Red | `/proc/net/dev` | `leer_red()` |
| Disco (lectura y escritura) | `/proc/diskstats` | `leer_disco_io()` |
| Procesos | `/proc/<PID>/stat` | `leer_procesos()` |
| Espacio en disco | `shutil.disk_usage("/")` | dentro de `_muestra()` |
| Carga | `os.getloadavg()` | dentro de `_muestra()` |
| Servicios | `systemctl list-units` | `leer_servicios()` |
| Puertos | `ss -tulnH` | `leer_puertos()` |
| Sesiones | `who` | `leer_sesiones()` |

### La idea clave: medir por diferencias

Muchos valores de `/proc` **no son instantáneos, sino contadores acumulados** desde que arrancó la máquina. Por ejemplo, la primera línea de `/proc/stat` es algo así:

```
cpu  4705 0 3210 182340 512 0 61 0 0 0
     user nice system idle iowait irq softirq steal …
```

Cada número es el tiempo total (en "ticks") que la CPU pasó en ese estado. Por sí solo no dice nada del momento actual. La solución es **leer dos veces y restar**:

```python
def leer_cpu():
    with open("/proc/stat") as f:
        campos = [int(x) for x in f.readline().split()[1:]]
    inactivo = campos[3] + campos[4]  # idle + iowait
    return sum(campos), inactivo, campos[4]
```

Y en `_muestra()`, con la lectura anterior guardada:

```python
d_total = cpu[0] - prev["cpu"][0]
d_inactivo = cpu[1] - prev["cpu"][1]
cpu_pct = 100 * (1 - d_inactivo / d_total)
```

Es decir:

```
CPU % = 100 × (1 − tiempo inactivo en estos 2 s / tiempo total en estos 2 s)
```

**El mismo truco sirve para todo lo que es una tasa:**

- **Red**: `/proc/net/dev` da los bytes totales recibidos y enviados por cada interfaz. Se suman todas menos `lo` (la interfaz local), y `(bytes_ahora − bytes_antes) / segundos` da los bytes por segundo.
- **Disco**: `/proc/diskstats` da los sectores leídos y escritos. Se multiplican por 512 para pasarlos a bytes y se aplica la misma resta. Solo se cuentan los discos enteros (`sda`) y no sus particiones (`sda1`), porque si no se contaría dos veces. Para distinguirlos, se comprueba si existe `/sys/block/<nombre>`.
- **CPU por proceso**: en `/proc/<PID>/stat`, los campos `utime` y `stime` son los ticks que ese proceso usó en modo usuario y en modo kernel. La diferencia entre dos lecturas, dividida por `SC_CLK_TCK` (ticks por segundo, normalmente 100) y por los segundos transcurridos, da el porcentaje.

### Un detalle con los nombres de proceso

`/proc/<PID>/stat` tiene este formato:

```
791 (claude) S 717 791 717 …
```

El nombre va entre paréntesis y **puede contener espacios o incluso paréntesis**, como `(Web Content)`. Si se separara la línea por espacios sin más, los campos se desplazarían. Por eso se busca el **último** `)`:

```python
cierre = stat.rindex(")")
nombre = stat[stat.index("(") + 1:cierre]
resto = stat[cierre + 2:].split()
```

### La memoria

Para la RAM se usa `MemAvailable` y no `MemFree`. Linux usa la memoria libre como caché de disco, así que `MemFree` siempre parece baja aunque esa caché se pueda liberar al instante. `MemAvailable` es la estimación del kernel de lo que realmente queda disponible:

```python
usado = MemTotal - MemAvailable
```

---

## 5. Paso 3: El muestreo en segundo plano

La clase `Monitor` hace la recogida de datos en un **hilo aparte**, para que el servidor web pueda seguir respondiendo mientras tanto.

```python
self.historial = deque(maxlen=max(10, int(HISTORIAL_MIN * 60 / INTERVALO)))
```

Una `deque` con `maxlen` es un **búfer circular**: con 15 minutos y una muestra cada 2 segundos caben 450 muestras. Cuando llega la 451, la más antigua se descarta automáticamente. La memoria usada es fija y no crece nunca.

### El bucle

```python
def bucle(self):
    while True:
        inicio = time.monotonic()
        try:
            resultado = self._muestra()
            if time.time() - self.ultimo_lento >= LENTO_CADA:
                lento = {...servicios, puertos, sesiones, ip...}
            ...
            with self.lock:
                ...guardar...
        except Exception as e:
            print(f"error de muestreo: {e!r}", flush=True)
        time.sleep(max(0.1, INTERVALO - (time.monotonic() - inicio)))
```

Puntos importantes:

- **Dos ritmos.** Leer `/proc` cuesta casi nada, así que se hace cada 2 segundos. En cambio, ejecutar `systemctl`, `ss` y `who` lanza procesos nuevos, así que eso se hace cada 10 segundos (`LENTO_CADA`).
- **`threading.Lock`.** El hilo de muestreo escribe y los hilos del servidor leen al mismo tiempo. El candado evita que una petición lea los datos a medio actualizar.
- **`try/except` general.** Si algo falla (por ejemplo, un proceso que desaparece justo mientras se lee), se registra el error y el bucle sigue. Sin esto, un solo error mataría el hilo y el panel se quedaría congelado sin avisar.
- **El `sleep` descuenta lo que tardó la muestra**, para que el intervalo sea de 2 segundos de verdad y no de "2 segundos más lo que tarde leer".
- **La primera muestra se descarta**, porque no hay una lectura anterior con la que restar.

---

## 6. Paso 4: El servidor HTTP

Se usa `ThreadingHTTPServer` de la librería estándar. Atiende cada petición en un hilo propio, así que una petición lenta no bloquea a las demás.

### Rutas

| Ruta | Método | Qué hace | ¿Pide sesión? |
|---|---|---|---|
| `/` | GET | Devuelve `index.html` | Sí |
| `/api/estado?desde=T` | GET | Devuelve los datos en JSON | Sí (si no hay sesión, responde 401) |
| `/login` | GET | Muestra la pantalla de inicio de sesión | No |
| `/login` | POST | Comprueba la contraseña y crea la sesión | No |
| `/salir` | GET | Cierra la sesión | No |
| `/salud` | GET | Responde `{"ok":true}`, útil para comprobar que está vivo | No |

### El parámetro `desde`

La primera vez, la página pide `/api/estado?desde=0` y recibe todo el historial. Después pide `/api/estado?desde=<hora de la última muestra que tiene>` y **solo recibe las muestras nuevas**, normalmente una. Así cada respuesta pesa unos pocos KB en lugar de reenviar los 15 minutos cada 2 segundos.

### Cabeceras de seguridad

Todas las respuestas llevan:

```
Cache-Control: no-store                  ← el navegador no guarda datos sensibles en caché
X-Content-Type-Options: nosniff          ← el navegador no "adivina" el tipo de archivo
Referrer-Policy: no-referrer             ← no se filtra la URL del panel a otras webs
Content-Security-Policy: default-src 'self'; … frame-ancestors 'none'; form-action 'self'
```

La **CSP** (Content Security Policy) le dice al navegador que solo cargue recursos del propio panel, que no permita que otra web lo meta en un `<iframe>` (eso protege contra el *clickjacking*) y que los formularios solo se envíen al propio panel.

`log_message` está vacío a propósito: si no, cada consulta (una cada 2 segundos) llenaría el log.

---

## 7. Paso 5: La página web

Todo está en `static/index.html`: HTML, CSS y JavaScript juntos, sin archivos externos.

### El bucle de actualización

```javascript
async function consultar() {
  if (!pausado) {
    const r = await fetch(`/api/estado?desde=${ultimoT}`, { cache: "no-store" });
    if (r.status === 401) { location.href = "/login"; return; }
    const e = await r.json();
    historial = historial.concat(e.historial).filter(d => d.t >= limite);
    actualizarTiles(e); actualizarPaneles(e); redibujar();
  }
  setTimeout(consultar, intervalo);
}
```

- Se usa `setTimeout` y no `setInterval`. Así, la siguiente consulta se programa cuando termina la anterior, y si el servidor tarda nunca se acumulan peticiones.
- Si el servidor responde 401 (sesión caducada), la página vuelve al login.
- Si la conexión falla, el indicador pasa de "En vivo" a "Sin conexión" y la página lo reintenta sola.

### Cómo se dibujan los gráficos

Cada gráfico es un `<svg>`. El proceso, en `geometria()` y `dibujar()`:

1. **Medir** el ancho y alto real del SVG en pantalla.
2. **Definir las escalas**, funciones que convierten datos en píxeles:
   ```javascript
   const x = t => izq + (ancho - izq - der) * (t - t0) / (t1 - t0);   // tiempo → píxel horizontal
   const y = v => arr + (alto - arr - abj) * (1 - v / tope);           // valor → píxel vertical
   ```
   La `y` está invertida porque en SVG el 0 está arriba.
3. **Elegir el tope del eje.** En CPU y memoria es fijo: 100 %. En red y disco depende de los datos, y `escalaBonita()` busca un paso "redondo" en potencias de 2 (256 B, 512 B, 1 KB, 2 KB…) para que las etiquetas sean legibles.
4. **Generar el trazo**: cada muestra se convierte en un punto `x,y` y todos se unen en un `<path d="M x1,y1 L x2,y2 L …">`.
5. **Rejilla y ejes**: líneas horizontales suaves y etiquetas de valor y de hora.
6. **Etiquetas directas.** En los gráficos con dos series (recibido y enviado), el nombre de cada una se escribe al final de su línea, además de en la leyenda. Si las dos etiquetas quedan demasiado cerca, se separan 13 px para que no se pisen.

### El tooltip

En `dibujarHover()`: al mover el ratón se calcula su posición horizontal, se busca **la muestra más cercana** y se dibujan una línea vertical punteada, un punto sobre cada serie y un cuadro con la hora y los valores. El cuadro cambia de lado si se saldría del borde.

### Accesibilidad y colores

Para el diseño se siguió una guía de visualización de datos con reglas concretas:

- **Paleta validada**: azul y naranja para las series, comprobados para que se distingan con los tipos comunes de daltonismo, en modo claro y en modo oscuro.
- **El color nunca va solo.** Las barras de estado (verde, amarillo, rojo) siempre llevan el texto "Normal", "Alto" o "Crítico", y las alertas llevan un icono (✓ ! ×).
- **Vista de tabla.** Cada gráfico tiene un botón para ver los datos como tabla.
- **Modo claro y oscuro.** Los colores son variables CSS (`--series-1`, `--surface-1`…) con valores distintos para cada modo. El botón "Tema" guarda tu elección en `localStorage`.
- **Números tabulares** (`font-variant-numeric: tabular-nums`), para que las cifras no "bailen" al cambiar.

### Protección contra inyección de HTML

Los nombres de procesos o servicios podrían contener caracteres como `<script>`. Antes de insertarlos en la página se pasan por `esc()`, que los convierte en texto inofensivo:

```javascript
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
```

### Umbrales

Están definidos en el servidor (`UMBRALES` en `monitor.py`) como pares (aviso, crítico):

| Métrica | Aviso | Crítico |
|---|---|---|
| CPU | 75 % | 90 % |
| Memoria | 80 % | 92 % |
| Swap | 40 % | 75 % |
| Disco | 80 % | 90 % |
| Carga | 1,5 × núcleos | 3 × núcleos |

---

## 8. Paso 6: El servicio de systemd

Para que el panel arranque solo y se recupere si falla, se creó un **servicio de usuario** en `~/.config/systemd/user/monitor.service`:

```ini
[Unit]
Description=Panel de monitoreo del sistema
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 -I %h/workspaces/monitor/monitor.py
Environment=MONITOR_HOST=0.0.0.0 MONITOR_PORT=8090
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

Línea por línea:

| Línea | Qué hace |
|---|---|
| `After=network-online.target` | Espera a que haya red antes de arrancar. |
| `ExecStart=… -I …` | El comando que se ejecuta. `-I` es el "modo aislado" de Python: ignora las variables de entorno `PYTHON*` y no carga módulos del directorio actual. `%h` es tu carpeta personal. |
| `Environment=` | Las variables de configuración: escuchar en todas las interfaces, en el puerto 8090. |
| `Restart=on-failure` y `RestartSec=3` | Si el proceso se cae, systemd lo vuelve a arrancar a los 3 segundos. |
| `NoNewPrivileges=yes` | El proceso nunca podrá ganar más permisos, ni siquiera usando programas como `sudo`. |
| `PrivateTmp=yes` | Le da un `/tmp` propio, separado del resto. |
| `ProtectSystem=strict` | Todo el sistema de archivos queda en **solo lectura** para el panel. Solo necesita leer, así que, aunque alguien encontrara un fallo, no podría modificar nada. |
| `MemoryMax=80M` | Si pasa de 80 MB, systemd lo detiene. |
| `CPUQuota=15%` | Nunca usará más del 15 % de la CPU. |
| `WantedBy=default.target` | Arranca cuando se inicia tu sesión de usuario. |

**¿Por qué "de usuario" y no de sistema?** Corre con tu usuario `waav`, no como root, y no hizo falta `sudo` para instalarlo. Así el panel tiene los mínimos permisos posibles.

### Comandos útiles

```sh
systemctl --user status monitor      # ¿está corriendo?
systemctl --user restart monitor     # reiniciarlo (después de cambiar el código o la contraseña)
systemctl --user stop monitor        # detenerlo
systemctl --user disable monitor     # que no arranque solo
journalctl --user -u monitor -f      # ver su log en vivo (inicios de sesión, errores)
```

### El "linger"

Por defecto, los servicios de usuario **se detienen cuando cierras todas tus sesiones**. Para que el panel siga corriendo aunque no estés conectado:

```sh
sudo loginctl enable-linger waav
```

---

## 9. Paso 7: La contraseña y las sesiones

### Cómo se guarda la contraseña

**Nunca se guarda la contraseña en sí**, solo un *hash* calculado con **scrypt**:

```python
def hash_clave(clave, sal=None):
    sal = sal or secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${sal.hex()}${h.hex()}"
```

- **Un hash** es una función de un solo sentido: de la contraseña sale la huella, pero de la huella no se puede volver a la contraseña.
- **La sal** son 16 bytes aleatorios que se mezclan con la contraseña. Hace que dos personas con la misma contraseña tengan huellas distintas, e impide usar tablas precalculadas de contraseñas comunes.
- **scrypt** está diseñado para ser **lento y consumir memoria** a propósito (`n=2**14` significa unos 16 MB por cálculo). Para ti, comprobar la contraseña una vez es instantáneo. Para alguien que intente millones de combinaciones, es carísimo.

El archivo queda así, con permisos `600` (solo tu usuario puede leerlo), dentro de una carpeta con permisos `700`:

```
scrypt$<sal en hexadecimal>$<hash en hexadecimal>
```

### Cómo se comprueba

```python
def verificar_clave(clave, guardado):
    _, sal, _ = guardado.split("$")
    return hmac.compare_digest(hash_clave(clave, bytes.fromhex(sal)), guardado)
```

Se recalcula el hash con la misma sal y se compara. Se usa `hmac.compare_digest` y no `==` porque `==` se detiene en el primer carácter distinto. Midiendo con mucha precisión cuánto tarda la respuesta, un atacante podría ir averiguando el hash carácter a carácter (eso se llama *ataque de tiempo*). `compare_digest` tarda siempre lo mismo.

### Las sesiones

Cuando la contraseña es correcta:

1. Se genera un **token aleatorio** con `secrets.token_urlsafe(32)` (256 bits, imposible de adivinar).
2. Se guarda en memoria, en la clase `Sesiones`, con su caducidad: 12 horas.
3. Se envía al navegador como cookie:
   ```
   Set-Cookie: monitor_sesion=<token>; Path=/; Max-Age=43200; HttpOnly; SameSite=Strict
   ```
   - `HttpOnly`: JavaScript no puede leerla, así que, aunque se colara código malicioso en la página, no podría robarla.
   - `SameSite=Strict`: el navegador no la envía en peticiones que vengan de otras webs, lo que protege contra ataques CSRF.
4. En cada petición posterior, el servidor busca el token de la cookie en su lista de sesiones activas.

**Las sesiones viven en memoria**, así que al reiniciar el servicio se pierden todas y hay que volver a entrar. Es un comportamiento seguro: reiniciar equivale a "cerrar todas las sesiones".

### Protección contra fuerza bruta

```python
MAX_FALLOS = 5         # intentos fallidos permitidos por IP...
VENTANA_FALLOS = 300   # ...en esta cantidad de segundos
```

- Cada intento fallido se apunta con la IP de origen y la hora.
- Con 5 fallos en 5 minutos, esa IP queda bloqueada, **aunque después ponga la contraseña correcta**, hasta que pasen los 5 minutos.
- Además, cada intento fallido espera 1 segundo antes de responder.
- Cada intento (correcto, fallido o bloqueado) se registra en el log con su IP.

### Seguro contra descuidos

En `main()`:

```python
if HASH is None and not local:
    sys.exit("El panel escucha en …, abierto a la red, pero no hay contraseña. …")
```

Si alguien configura el panel para escuchar en la red y borra o pierde el archivo de contraseña, el panel **no arranca**, en lugar de quedar abierto sin protección.

### Cambiar la contraseña

```sh
python3 ~/workspaces/monitor/monitor.py --cambiar-clave
systemctl --user restart monitor
```

Pide la contraseña dos veces sin mostrarla en pantalla (con `getpass`) y exige al menos 8 caracteres.

La contraseña inicial se generó con `secrets`, el generador aleatorio criptográfico de Python: 4 grupos de 4 caracteres, con un alfabeto sin caracteres confusos (sin `0`/`o`, `1`/`l`/`i`).

---

## 10. Paso 8: Las pruebas

La VM no tiene navegador, así que todo se probó con `curl`, arrancando una copia aparte en el puerto **8091** para no tocar el servicio real:

```sh
MONITOR_CLAVE=/ruta/clave_de_prueba MONITOR_HOST=0.0.0.0 MONITOR_PORT=8091 python3 monitor.py
```

| Prueba | Comando | Resultado esperado | Resultado obtenido |
|---|---|---|---|
| Entrar sin sesión | `curl -w '%{http_code}' URL/` | Redirige al login (303) | ✅ 303 → /login |
| API sin sesión | `curl URL/api/estado` | 401 | ✅ 401 |
| Contraseña incorrecta | `curl -d clave=mala URL/login` | 401 | ✅ 401 |
| Contraseña correcta | `curl -c cookies -d clave=… URL/login` | 303 y cookie `HttpOnly` | ✅ |
| API con sesión | `curl -b cookies URL/api/estado` | 200 con los datos | ✅ 200 |
| Cerrar sesión | `curl -b cookies URL/salir` y luego la API | 401 | ✅ 401 |
| Fuerza bruta | 5 intentos fallidos y luego la contraseña correcta | Bloqueado | ✅ "Demasiados intentos" |
| Abierto a la red sin contraseña | arrancar sin archivo de contraseña en `0.0.0.0` | Se niega a arrancar | ✅ exit 1 |

También se comprobó que la API devolvía datos coherentes con lo que muestra el sistema (`free`, `df`, `ss`, `who`) y que el servicio consume unos 20 MB de RAM y menos del 2 % de CPU.

---

## 11. Problemas encontrados y cómo se resolvieron

### IPv6 con el nombre de la interfaz

`ss` muestra algunas direcciones así: `[fe80::5bf6:2f66:9795:5e8e%enp0s3]:546`. El código quitaba primero los corchetes y luego cortaba por `%`, así que quedaba un `]` suelto al final.

**Solución:** invertir el orden. Primero se corta por `%` y luego se quitan los corchetes:

```python
direccion = direccion.split("%")[0].strip("[]")
```

### Puertos de DHCP que no son servicios

Aparecían los puertos UDP 68 y 546 marcados como "expuestos a la red". En realidad son los **clientes DHCP** con los que la máquina pide su IP al router (IPv4 e IPv6), y no aceptan conexiones.

**Solución:** excluirlos de la lista para no dar falsas alarmas.

### El formato de `who` con SSH

Para sesiones SSH, las versiones nuevas de `who` escriben `waav  sshd pts/0  2026-12-04 23:48 (10.35.254.40)`: la terminal ocupa dos palabras. El código daba por hecho que era una sola, y la fecha salía mal.

**Solución:** buscar el campo que parece una fecha (empieza por 4 dígitos y tiene guiones) y tomar como terminal todo lo que hay entre el usuario y la fecha.

### No se podía entrar desde el host

Al principio el panel escuchaba en `127.0.0.1`, que solo es accesible desde dentro de la VM. Por eso `http://10.35.254.157:8090` no funcionaba desde el host.

**Solución:** había dos opciones: un túnel SSH (`ssh -L 8090:localhost:8090 …`) o abrir el panel a la red. Se eligió abrir a la red (`MONITOR_HOST=0.0.0.0`), añadiendo antes todo el sistema de contraseña y sesiones del paso 7.

---

## 12. Compartir archivos entre el host y la VM

Como el host ya se conecta a la VM por SSH, se puede usar esa misma conexión para pasar archivos. **Todos estos comandos se ejecutan en una terminal del host.** `scp` y `sftp` vienen incluidos con SSH en Linux, macOS y Windows 10/11 (PowerShell).

### `scp`: copiar archivos

La sintaxis es `scp ORIGEN DESTINO`. El lado remoto se escribe `usuario@ip:ruta`.

```sh
# Subir un archivo del host a la VM (queda en tu carpeta personal)
scp archivo.txt waav@10.35.254.157:~/

# Subir a una carpeta concreta
scp foto.png waav@10.35.254.157:~/workspaces/sandbox/

# Bajar un archivo de la VM al host (a la carpeta actual, indicada con ".")
scp waav@10.35.254.157:~/workspaces/monitor/COMO-LO-MONTE.md .

# Carpetas enteras: añade -r (recursivo)
scp -r miProyecto waav@10.35.254.157:~/workspaces/
scp -r waav@10.35.254.157:~/workspaces/monitor ./monitor-copia
```

### `sftp`: modo interactivo

```sh
sftp waav@10.35.254.157
```

Dentro de `sftp`:

| Comando | Qué hace |
|---|---|
| `ls` / `cd` | Listar o moverse **en la VM** |
| `lls` / `lcd` | Listar o moverse **en el host** (la `l` es de "local") |
| `put archivo` | Subir del host a la VM |
| `get archivo` | Bajar de la VM al host |
| `put -r carpeta` / `get -r carpeta` | Subir o bajar carpetas |
| `exit` | Salir |

### `rsync`: sincronizar (opcional)

`rsync` solo copia lo que cambió, y puede retomar una copia interrumpida. Es ideal para carpetas grandes o copias repetidas. **No está instalado en la VM**, y debe estar en los dos lados:

```sh
sudo apt install rsync                                            # en la VM (y en el host si es Linux)
rsync -avz --progress miProyecto/ waav@10.35.254.157:~/workspaces/miProyecto/
```

Cuidado con la `/` final de la carpeta de origen: `miProyecto/` copia su *contenido*, mientras que `miProyecto` copia la carpeta en sí.

### Atajo: un alias en `~/.ssh/config`

En el **host**, crea o edita el archivo `~/.ssh/config` (en Windows: `C:\Users\<tú>\.ssh\config`):

```
Host sue
    HostName 10.35.254.157
    User waav
```

A partir de ahí, todo se acorta:

```sh
ssh sue
scp archivo.txt sue:~/
sftp sue
```

### Con interfaz gráfica

- **Windows:** [WinSCP](https://winscp.net) o [FileZilla](https://filezilla-project.org). Elige el protocolo **SFTP**, el host `10.35.254.157`, el puerto 22 y el usuario `waav`.
- **Linux (Nautilus/Archivos):** en "Otras ubicaciones", conectarse a `sftp://waav@10.35.254.157`.
- **macOS:** FileZilla o Cyberduck.

---

## 13. Limitaciones y mejoras posibles

| Limitación | Consecuencia | Posible mejora |
|---|---|---|
| **HTTP sin cifrar** | Alguien que espíe la misma red podría ver la contraseña o la cookie mientras viajan. | Añadir HTTPS con un certificado propio (el navegador mostrará un aviso) o usar solo el túnel SSH en redes compartidas. |
| **Sin firewall** | Los puertos 22 y 8090 quedan abiertos a toda la red `10.35.254.x`. | Instalar `ufw` y permitir solo la IP del host. |
| **Sin intentos de SSH** | No se ven los ataques al puerto 22. | `sudo usermod -aG adm waav` y añadir una sección que lea el log de SSH. |
| **El historial vive en memoria** | Al reiniciar, se pierden los gráficos de los últimos 15 minutos. | Guardar las muestras en SQLite y ofrecer rangos más largos (1 h, 24 h). |
| **Sin notificaciones** | Tienes que mirar el panel para enterarte de un problema. | Enviar alertas (Telegram, correo, ntfy.sh) cuando algo pase a "crítico". |
| **Sesiones en memoria** | Al reiniciar el servicio hay que volver a entrar. | Es aceptable, e incluso deseable por seguridad. |
| **Sin linger activado** | El panel se detiene al cerrar todas las sesiones. | `sudo loginctl enable-linger waav` |
