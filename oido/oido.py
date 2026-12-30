"""Oído de la casa: escucha, transcribe, entiende y acciona. Todo corre en la Mac.
No guarda audio ni texto. Sin --real no acciona nada: solo muestra qué haría."""
import argparse, collections, functools, hashlib, hmac, http.client, json, os, queue, re, secrets
import socketserver, subprocess, sys, threading, time, unicodedata, urllib.request

HA = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODELO = os.environ.get("MODELO", "qwen2.5:3b")
WHISPER = os.environ.get("WHISPER", "small")
QWEN = os.environ.get("QWEN_GGUF", "")  # si apunta a un archivo, Qwen corre acá adentro, sin Ollama
PAUSA = os.path.expanduser("~/.oido-pausa")
# Ayuda a Whisper. Los verbos van primero: si la lista termina en "bajá", Whisper se come el "bajá" de la frase.
PALABRAS = "prendé, apagá, poné, subí, bajá, cerrá, abrí, aire, luz, persiana, cortina, calefacción"
BLOQUE = 960            # bytes: 30 ms a 16 kHz, 16 bits, mono
VIEJA = 6               # segundos: una frase más atrasada que esto se descarta
CAMBIAR = "cambiar"
ERRORES = (OSError, RuntimeError, ValueError, KeyError, TypeError, http.client.HTTPException)

# Los aparatos de cada ambiente. Lo que no está acá, no existe para Oído.
AMBIENTES = {}  # se eligen en la pantalla
# Lista cerrada: acción -> (aparato, dominio, servicio, datos).
ACCIONES = {
    "aire_frio": ("aire", "climate", "set_hvac_mode", {"hvac_mode": "cool"}),
    "aire_calor": ("aire", "climate", "set_hvac_mode", {"hvac_mode": "heat"}),
    "aire_apagar": ("aire", "climate", "turn_off", {}),
    "luz_suave": ("luz", "light", "turn_on", {"brightness_pct": 25, "color_temp_kelvin": 2700}),
    "luz_fuerte": ("luz", "light", "turn_on", {"brightness_pct": 100}),
    "luz_apagar": ("luz", "light", "turn_off", {}),
    "persiana_abrir": ("persiana", "cover", "open_cover", {}),
    "persiana_cerrar": ("persiana", "cover", "close_cover", {}),
}
INTENCIONES = ["nada", "tengo_calor", "tengo_frio"] + list(ACCIONES)

SISTEMA = """Sos el filtro de un micrófono en un dormitorio argentino. Te llega una frase suelta y elegís una intención.

nada: charla, tele, noticias, relatos, preguntas, frases hechas, otras personas, otros lugares, pedidos negados.
tengo_calor: quien habla se queja del calor que siente acá y ahora.
tengo_frio: quien habla se queja del frío que siente acá y ahora.
aire_frio: pide prender el aire acondicionado.
aire_calor: pide prender la calefacción.
aire_apagar: pide apagar el aire o la calefacción.
luz_fuerte: pide más luz, o se queja de que está oscuro o no ve.
luz_suave: pide luz baja o un ambiente tranquilo, o se queja de que la luz es muy fuerte.
luz_apagar: pide apagar la luz.
persiana_abrir: pide abrir o subir la persiana.
persiana_cerrar: pide cerrar o bajar la persiana, o se queja del sol que entra.

La mayoría de las frases son "nada". Ante la duda, "nada"."""

# Cómo se habla en casa. Si entiende mal una frase, agregala acá y volvé a correr evaluar.py.
EJEMPLOS = [
    ("che, ¿compraste la leche?", "nada"),
    ("me muero, qué calor que hace acá", "tengo_calor"),
    ("mi vieja se compró una lámpara divina", "nada"),
    ("está oscurísimo esto", "luz_fuerte"),
    ("mañana llueve en toda la costa", "nada"),
    ("me estoy asando", "tengo_calor"),
    ("qué frialdad la de ese vendedor", "nada"),
    ("brrr, me congelo", "tengo_frio"),
    ("no, así de temperatura estoy perfecto", "nada"),
    ("bajá la intensidad de la luz", "luz_suave"),
    ("apagó todo y se fue", "nada"),
    ("cortá la luz", "luz_apagar"),
    ("la sopa está caliente", "nada"),
    ("no se ve nada acá", "luz_fuerte"),
    ("dejá que entre el sol", "persiana_abrir"),
    ("ofertas en ventiladores y estufas", "nada"),
    ("esto es una heladera", "tengo_frio"),
    ("esta luz me mata los ojos", "luz_suave"),
    ("en Miami hacía un calor tremendo", "nada"),
    ("el sol me está quemando la cara", "persiana_cerrar"),
    ("subí la luz", "luz_fuerte"),
    ("poneme algo relajado", "luz_suave"),
    ("ya está, sacá el aire", "aire_apagar"),
    ("¿a cuánto está el metro de cable?", "nada"),
    ("arrancá el aire", "aire_frio"),
    ("quiero calefacción", "aire_calor"),
    ("tengo una reunión a las cinco", "nada"),
]


def avisar(mensaje):
    print(mensaje, flush=True)


# ---------- Entender ----------
def normalizar(frase):
    s = unicodedata.normalize("NFD", frase.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


VETOS = [re.compile(p) for p in (
    # negaciones
    r"\bno (?:(?:me|le|lo|la|les|los|las) )*(?:prend|apagu|encend|enciend|pong|toqu|baj|sub|abr|cierr)(?:as|es|an|en|a|e)\b",
    r"\bno (?:hace falta|quiero que)\b", r"\bni se te ocurra\b", r"\bdej\w* (?:el aire|la luz|la persiana)\b",
    # otro momento
    r"\b(?:ayer|anoche|anteayer|el otro dia|la semana pasada|el ano pasado)\b", r"(?<!\besta )(?<!\bla )\bmanana\b",
    # una orden sobre algo que no manejamos (puerta, canilla, tele...)
    r"\b(?:abri|cerra|cierra|prende|encende|enciende|apaga|baja|subi)(?:me|le)? (?:el|la|los|las) "
    r"(?!(?:aire|calefaccion|luz|luces|tira|led|persiana|cortina|brillo|intensidad)\b)\w+",
)]
# Si nombran otro lugar, no es para este ambiente.
LUGARES = r"comedor|living|cocina|bano|balcon|pasillo|oficina|calle|auto|coche|escuela|gimnasio|pieza de las nenas"

_PRE = r"(?:(?:che|dale|bueno|ok|a ver|por favor|uf+|ay|ah|oh|dios|la puta madre) )*"
_POS = r"(?: (?:por favor|dale|che|ya|ahora|aca|de la pieza|de la habitacion|en la pieza|en la habitacion))*"
_ON = r"(?:prende|prendeme|encende|enciende|pone|poneme)"
RAPIDAS = [(re.compile(_PRE + p + _POS), i) for p, i in (
    (_ON + r" el aire(?: acondicionado)?(?: en frio)?", "aire_frio"),
    (_ON + r" (?:la calefaccion|el aire en calor)", "aire_calor"),
    (r"apaga(?:me)? (?:el aire(?: acondicionado)?|la calefaccion)", "aire_apagar"),
    (_ON + r" (?:la luz|las luces|la tira)", "luz_fuerte"),
    (r"apaga(?:me)? (?:la luz|las luces|la tira)", "luz_apagar"),
    (r"baja(?:me)?(?: un (?:poco|toque))? (?:la luz|las luces)(?: un (?:poco|toque))?", "luz_suave"),
    (r"subi(?:me)?(?: un (?:poco|toque))? (?:la luz|las luces)(?: un (?:poco|toque))?", "luz_fuerte"),
    (r"(?:subi|abri|levanta)(?:me)? la (?:persiana|cortina)", "persiana_abrir"),
    (r"(?:baja|cerra|cierra)(?:me)? la (?:persiana|cortina)", "persiana_cerrar"),
    (r"(?:que calor(?: que)?(?: hace| tengo)?|(?:tengo|hace)(?: mucho)? calor|me muero de calor)", "tengo_calor"),
    (r"(?:que frio(?: que)?(?: hace| tengo)?|(?:tengo|hace)(?: mucho)? frio|me muero de frio|me congele)", "tengo_frio"),
)]

# Nombran un aparato sin decir qué hacer (o el verbo no se oyó): adivinar puede hacer lo contrario.
SIN_VERBO = re.compile(_PRE + r"(?:me )?(?:un (?:poco|toque) )?(?:(?:el|la|los|las) )?(?:aire(?: acondicionado)?|"
                       r"calefaccion|luz|luces|tira(?: led)?|led|persianas?|cortinas?)" + _POS)

# El modelo no elige para qué lado va una persiana: si la nombran, la frase lo tiene que decir.
SENTIDO = {"persiana_abrir": re.compile(r"\b(?:sub|abr|levant|alz|arriba|corre)"),
           "persiana_cerrar": re.compile(r"\b(?:baj|cerr|cierr|tap|abajo|sol\b)")}


def adivinado(intencion, frase):
    n = normalizar(frase)
    return intencion in SENTIDO and bool(re.search(r"\b(?:persiana|cortina)", n)) and not SENTIDO[intencion].search(n)


def sin_modelo(frase, ambiente="pieza"):
    """Resuelve lo obvio al toque. Devuelve None si hace falta preguntarle al modelo."""
    n = normalizar(frase)
    if not n or len(n.split()) > 25 or any(v.search(n) for v in VETOS) or SIN_VERBO.fullmatch(n):
        return "nada"
    otros = [l for l in LUGARES.split("|") if l != ambiente]
    if re.search(rf"\b(?:del|al|en|en el|en la|de la) (?:{'|'.join(otros)})\b", n):
        return "nada"
    if "?" in frase:
        return None
    return next((i for p, i in RAPIDAS if p.fullmatch(n)), None)


MENSAJES = [{"role": "system", "content": SISTEMA}]
for _f, _i in EJEMPLOS:
    MENSAJES += [{"role": "user", "content": _f},
                 {"role": "assistant", "content": json.dumps({"intencion": _i})}]


FORMATO = {"type": "object", "required": ["intencion"],
           "properties": {"intencion": {"type": "string", "enum": INTENCIONES}}}


@functools.cache
def qwen_adentro(archivo):
    from llama_cpp import Llama
    return Llama(archivo, n_ctx=4096, n_gpu_layers=-1, verbose=False)


def preguntar_modelo(frase, espera=20):
    mensajes = MENSAJES + [{"role": "user", "content": frase}]
    if QWEN:
        r = qwen_adentro(QWEN).create_chat_completion(
            mensajes, temperature=0, max_tokens=40,
            response_format={"type": "json_object", "schema": FORMATO})["choices"][0]
    else:
        r = pedir(f"{OLLAMA}/api/chat", {
            "model": MODELO, "stream": False, "keep_alive": -1, "format": FORMATO,
            "options": {"temperature": 0, "num_predict": 40}, "messages": mensajes}, espera=espera)
    try:
        i = json.loads(r["message"]["content"])["intencion"]
    except (KeyError, TypeError, ValueError):
        return "nada"
    return i if i in INTENCIONES and not adivinado(i, frase) else "nada"


def entender(frase, ambiente="pieza"):
    return sin_modelo(frase, ambiente) or preguntar_modelo(frase)


# ---------- Hablar con los demás ----------
_red = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # todo es local: sin proxy


def pedir(url, datos=None, cab=None, espera=20):
    req = urllib.request.Request(url, headers={"Content-Type": "application/json", **(cab or {})},
                                 data=None if datos is None else json.dumps(datos).encode())
    with _red.open(req, timeout=espera) as r:
        return json.loads(r.read() or b"null")


def llavero(servicio):
    r = subprocess.run(["security", "find-generic-password", "-s", servicio, "-w"],
                       capture_output=True, text=True)
    if r.returncode or not r.stdout.strip():
        sys.exit(f'Falta "{servicio}" en el Llavero. Guardalo con:\n'
                 f'  security add-generic-password -U -a "$USER" -s {servicio} -w')
    return r.stdout.strip()


class Casa:
    def __init__(self, real, token):
        self.real, self.ultima = real, {}
        self.cab = {"Authorization": f"Bearer {token}"}

    def estado(self, entidad):
        return pedir(f"{HA}/api/states/{entidad}", cab=self.cab, espera=5)["state"]

    def resolver(self, intencion, ambiente):
        """'Tengo calor/frío' depende de cómo esté el aire ahora."""
        if intencion not in ("tengo_calor", "tengo_frio"):
            return intencion if intencion in ACCIONES else None
        modo = self.estado(AMBIENTES[ambiente]["aire"])
        if modo in ("unavailable", "unknown"):
            return None
        if intencion == "tengo_calor":
            return {"heat": "aire_apagar", "cool": None}.get(modo, "aire_frio")
        return None if modo in ("off", "heat") else "aire_apagar"

    def procesar(self, frase, ambiente="pieza"):
        accion = self.resolver(entender(frase, ambiente), ambiente)
        if not accion:
            return None
        clave = (ambiente, accion)
        if time.monotonic() - self.ultima.get(clave, -99) < 15:  # no repetir lo mismo
            return None
        aparato, dominio, servicio, datos = ACCIONES[accion]
        entidad = AMBIENTES[ambiente].get(aparato)
        if not entidad:
            return None
        if self.real:
            pedir(f"{HA}/api/services/{dominio}/{servicio}", {"entity_id": entidad, **datos}, self.cab, 10)
        self.ultima[clave] = time.monotonic()
        avisar("ok" if self.real else f"HARÍA: {accion} ({ambiente})")
        return accion


# ---------- Pausa ----------
def pausado():
    try:
        with open(PAUSA) as f:
            hasta = f.read().strip()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        return not hasta or time.time() < float(hasta)
    except ValueError:
        return True


def pausar(minutos):
    with open(PAUSA, "w") as f:
        f.write(str(time.time() + minutos * 60) if minutos else "")


def seguir():
    if os.path.exists(PAUSA):
        os.remove(PAUSA)


# ---------- Escuchar ----------
def frases(bloques, es_voz, fin=20, minimo=10, maximo=400):
    """Junta bloques de 30 ms: arranca al oír voz y corta tras 0,6 s de silencio."""
    previo, actual, voz, silencio = collections.deque(maxlen=10), [], 0, 0
    for b in bloques:
        habla = es_voz(b)
        if not actual:
            previo.append((b, habla))
            if sum(h for _, h in previo) >= 5:
                actual = [x for x, _ in previo]
                voz, silencio = sum(h for _, h in previo), 0
                previo.clear()
            continue
        actual.append(b)
        voz, silencio = voz + habla, 0 if habla else silencio + 1
        if silencio >= fin or len(actual) >= maximo:
            if voz >= minimo:
                yield b"".join(actual)
            actual = []


def cortar(bloques, ambiente, cola):
    """El portero: de todo lo que entra, deja pasar solo las frases."""
    import webrtcvad
    vad = webrtcvad.Vad(3)
    for audio in frases(bloques, lambda b: vad.is_speech(b, 16000)):
        cola.put((time.monotonic(), ambiente, audio))


def microfono_mac(mic, ambiente, cola, parar):
    """Micrófono de la Mac. En pausa lo cierra de verdad."""
    import sounddevice as sd
    while not parar.is_set():
        if pausado():
            time.sleep(1)
            continue
        entrada = queue.Queue()

        def bloques():
            n = 0
            while True:
                yield entrada.get(timeout=5)  # si el micrófono se muere, corta y avisa
                n += 1
                if n % 17 == 0 and (parar.is_set() or pausado()):
                    return
        with sd.RawInputStream(samplerate=16000, blocksize=BLOQUE // 2, channels=1, dtype="int16",
                               device=mic, callback=lambda d, *_: entrada.put(bytes(d))):
            cortar(bloques(), ambiente, cola)


def servidor_red(puerto, clave, cola, parar):
    """Puerta para los ESP32. Protocolo:
    Oído manda un desafío + salto de línea. El ESP32 contesta una línea: ambiente, espacio,
    HMAC-SHA256(clave, "desafío ambiente") en hexa. Después, audio crudo: 16 kHz, 16 bits, mono."""
    class Microfono(socketserver.StreamRequestHandler):
        timeout = 10

        def handle(self):
            try:
                desafio = secrets.token_hex(16)
                self.wfile.write(desafio.encode() + b"\n")
                ambiente, _, firma = self.rfile.readline(200).decode("ascii").strip().partition(" ")
                buena = hmac.new(clave.encode(), f"{desafio} {ambiente}".encode(), hashlib.sha256).hexdigest()
                if ambiente not in AMBIENTES or not hmac.compare_digest(firma, buena):
                    return
                avisar(f"Micrófono conectado: {ambiente}")
                cortar(self.bloques(), ambiente, cola)
                avisar(f"Micrófono desconectado: {ambiente}")
            except (OSError, ValueError):
                pass

        def bloques(self):
            n, pausa = 0, pausado()
            while len(b := self.rfile.read(BLOQUE)) == BLOQUE:
                n += 1
                if parar.is_set():
                    return
                if n % 17 == 0:
                    pausa = pausado()
                yield bytes(BLOQUE) if pausa else b  # en pausa, para Oído todo es silencio

    class Servidor(socketserver.ThreadingTCPServer):
        allow_reuse_address = daemon_threads = True
    return Servidor(("0.0.0.0", puerto), Microfono)


def crear_transcriptor():
    import numpy as np
    from faster_whisper import WhisperModel
    whisper = WhisperModel(WHISPER, device="cpu", compute_type="int8")

    def transcribir(audio):
        x = np.frombuffer(audio, np.int16).astype(np.float32) / 32768
        # Un solo intento y corto: con audio confuso, los reintentos de Whisper tardan más de un minuto.
        segs, _ = whisper.transcribe(x, language="es", beam_size=1, condition_on_previous_text=False,
                                      hotwords=PALABRAS, temperature=0.0, max_new_tokens=60)
        return " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.6)
    return transcribir


def atender(casa, transcribir, cola):
    """El jefe: agarra una frase por vez, venga del micrófono que venga."""
    while True:
        item = cola.get()
        if item is None or item == CAMBIAR:
            return item
        if isinstance(item, Exception):
            raise item
        llegada, ambiente, audio = item
        t0 = time.monotonic()
        if t0 - llegada > VIEJA or pausado():
            continue
        try:
            texto = transcribir(audio)
            t1 = time.monotonic()
            if not texto:
                continue
            if not casa.real:
                avisar(f"oí ({ambiente}): {texto}")
            casa.procesar(texto, ambiente)
            if not casa.real:
                t2 = time.monotonic()
                avisar(f"   silencio 0.6 + cola {t0 - llegada:.1f} + whisper {t1 - t0:.1f}"
                       f" + decidir {t2 - t1:.1f} = {0.6 + t2 - llegada:.1f}s")
        except ERRORES as e:  # nunca imprimir la frase acá: esto puede ir a un log
            avisar(f"error: {type(e).__name__}")


def abrir_entrada(mic, red, cola):
    """Empieza a escuchar una entrada. Devuelve la función que la cierra."""
    parar = threading.Event()
    if red:
        servidor = servidor_red(red, llavero("oido-microfonos"), cola, parar)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()

        def cerrar():
            parar.set()
            servidor.shutdown()
            servidor.server_close()
        return cerrar

    def local():
        try:
            microfono_mac(mic, "pieza", cola, parar)
        except Exception as e:  # que el programa termine y no quede sordo en silencio
            cola.put(e if not isinstance(e, queue.Empty) else RuntimeError("el micrófono dejó de mandar audio"))
    hilo = threading.Thread(target=local, daemon=True)
    hilo.start()

    def cerrar():
        parar.set()
        hilo.join(6)
    return cerrar


def elegir_entrada():
    """Menú de entradas de audio. Devuelve (mic, puerto de red)."""
    import sounddevice as sd
    sd._terminate()  # vuelve a buscar, por si enchufaste algo recién
    sd._initialize()
    mics = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
    print("\n¿Por dónde escucho?")
    for n, (_, nombre) in enumerate(mics, 1):
        print(f"  {n}. {nombre}")
    print(f"  {len(mics) + 1}. ESP32 por WiFi")
    while True:
        r = input("Número: ").strip()
        if r.isdigit() and 1 <= int(r) <= len(mics) + 1:
            return (mics[int(r) - 1][0], None) if int(r) <= len(mics) else (None, 8765)


def escuchar(casa, mic, red, elegir=False):
    print("Cargando...", flush=True)
    transcribir = crear_transcriptor()
    preguntar_modelo("hola", espera=180)
    while True:
        cola = queue.Queue()
        if elegir:
            mic, red = elegir_entrada()
        try:
            cerrar = abrir_entrada(mic, red, cola)
        except (SystemExit, OSError) as e:
            if not elegir:
                raise
            print("No se pudo abrir esa entrada:", e)
            continue
        print(f"Escuchando {'por WiFi, puerto ' + str(red) if red else 'el micrófono de la Mac'}. "
              + ("Enter para cambiar de entrada, " if elegir else "") + "Ctrl+C para cortar.", flush=True)
        if elegir:
            threading.Thread(target=lambda c=cola: (sys.stdin.readline(), c.put(CAMBIAR)), daemon=True).start()
        try:
            if atender(casa, transcribir, cola) != CAMBIAR:
                return
        finally:
            cerrar()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--real", action="store_true", help="acciona de verdad")
    p.add_argument("--texto", action="store_true", help="probar escribiendo")
    p.add_argument("--estado", action="store_true", help="leer los aparatos sin tocar nada")
    p.add_argument("--microfonos", action="store_true", help="listar micrófonos")
    p.add_argument("--mic", help="número o parte del nombre del micrófono")
    p.add_argument("--elegir", action="store_true", help="menú para elegir la entrada y cambiarla en vivo")
    p.add_argument("--red", type=int, nargs="?", const=8765, metavar="PUERTO", help="recibir audio de los ESP32")
    p.add_argument("--pausar", type=float, nargs="?", const=0, metavar="MINUTOS", help="dejar de escuchar")
    p.add_argument("--seguir", action="store_true", help="volver a escuchar")
    a = p.parse_args()
    if a.pausar is not None:
        pausar(a.pausar)
        return print("En pausa.")
    if a.seguir:
        seguir()
        return print("Escuchando de nuevo.")
    if a.microfonos:
        import sounddevice as sd
        return print(sd.query_devices())
    casa = Casa(a.real, llavero("oido-casa"))
    if a.estado:
        for ambiente, aparatos in AMBIENTES.items():
            for nombre, entidad in aparatos.items():
                print(f"{ambiente} / {nombre}: {casa.estado(entidad)}")
        return
    try:
        while a.texto:
            print(casa.procesar(input("> ")) or "nada")
        escuchar(casa, int(a.mic) if a.mic and a.mic.isdigit() else a.mic, a.red, a.elegir)
    except (KeyboardInterrupt, EOFError):
        print("\nChau.")


if __name__ == "__main__":
    main()
