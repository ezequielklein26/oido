FROM ubuntu:24.04 AS armado
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake git curl ca-certificates python3-venv python3-dev \
 && python3 -m venv /piezas
# El motor de Qwen se compila en la máquina donde va a correr, para aprovechar su procesador.
RUN /piezas/bin/pip install --no-cache-dir llama-cpp-python==0.3.38
COPY piezas.txt /
RUN /piezas/bin/pip install --no-cache-dir -r /piezas.txt
RUN mkdir -p /modelos/whisper && cd /modelos/whisper \
 && for f in config.json model.bin tokenizer.json vocabulary.txt; do \
      curl -fsSL --retry 5 -o $f https://huggingface.co/Systran/faster-whisper-small/resolve/main/$f || exit 1; done
RUN curl -fsSL --retry 5 -o /modelos/qwen.gguf \
      https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf \
 && echo "626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d  /modelos/qwen.gguf" | sha256sum -c

FROM ubuntu:24.04
ARG BUILD_VERSION=dev
ARG BUILD_ARCH=amd64
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"
RUN apt-get update && apt-get install -y --no-install-recommends python3 libportaudio2 libasound2-plugins libgomp1 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=armado /modelos /modelos
COPY --from=armado /piezas /piezas
COPY oido.py principal.py pagina.html /app/
ENV WHISPER=/modelos/whisper QWEN_GGUF=/modelos/qwen.gguf HF_HUB_OFFLINE=1 HA_URL=http://supervisor/core PYTHONUNBUFFERED=1
CMD ["/piezas/bin/python", "/app/principal.py"]
