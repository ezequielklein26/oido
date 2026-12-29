# Oído

Escucha sin palabra clave y maneja aire, luz y persiana. Whisper, Qwen y su motor van adentro: después de instalarla no usa internet, y no hace falta pegar ningún token.

## Qué necesita
- 16 GB de memoria recomendados (Oído ocupa unos 3) y 20 GB de disco libres para instalarla; instalada ocupa unos 6.
- **No instalarla en un Home Assistant Green**: no le alcanza la memoria y puede frenar la casa.

## Instalar
1. Ajustes → Aplicaciones → Tienda → tres puntitos → Repositorios.
2. Pegar `https://github.com/ezequielklein26/oido` y agregar.
3. Buscar **Oído** en la lista e instalar. Baja 2,6 GB y compila el motor: la primera vez tarda.

## Configurar
En el menú lateral, **Oído**:
1. **Ambientes**: agregar uno y elegir su aire, su luz y su persiana. Solo toca lo elegido. Cerraduras, válvulas, cámaras y portones no se pueden elegir.
2. **Micrófonos**: los de WiFi aparecen solos; se les elige el ambiente. El USB se elige en la configuración de audio de la aplicación.
3. Arranca en **modo prueba**. "Accionar de verdad" se activa a mano.

## Privacidad
No guarda audio ni texto: lo último que oyó está solo en memoria. El audio de los micrófonos viaja sin cifrar por la red de casa.

## Falta
Programa del ESP32, que gane un solo micrófono cuando dos oyen lo mismo, y la pausa automática de Shabat.
