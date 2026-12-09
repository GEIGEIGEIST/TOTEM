# For hosting on a server. On the Mac use ./run.sh instead.
# Same image firmware/builder.py uses for ZMK v0.3.0; the server builds inside it.
FROM zmkfirmware/zmk-build-arm:3.5

WORKDIR /app
COPY server/ server/
COPY web/ web/
COPY firmware/ firmware/

ENV TOTEM_BUILDER=local \
    TOTEM_HOST=0.0.0.0 \
    TOTEM_PORT=8737 \
    TOTEM_DATA_DIR=/data \
    TOTEM_WORKSPACE=/workspace/totem-zmk \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

VOLUME ["/data", "/workspace"]
EXPOSE 8737
CMD ["python3", "-m", "server.app"]
