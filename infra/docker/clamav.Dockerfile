# PDOS Next — Isolated ClamAV Daemon Container (P248 / P0-3)
# Runs clamd on internal Docker network TCP 3310 (never published publicly) with freshclam updates.
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=Asia/Shanghai

RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends clamav-daemon clamav-freshclam ca-certificates; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /var/lib/clamav /run/clamav /var/log/clamav; \
    chown -R clamav:clamav /var/lib/clamav /run/clamav /var/log/clamav

RUN printf '%s\n' \
    'TCPSocket 3310' \
    'TCPAddr 0.0.0.0' \
    'Foreground yes' \
    'User clamav' \
    'DatabaseDirectory /var/lib/clamav' \
    'TemporaryDirectory /tmp' \
    'LogTime yes' \
    'LogClean no' \
    'OfficialDatabaseOnly yes' \
    'Bytecode yes' \
    'BytecodeUnsigned no' \
    'StreamMaxLength 60M' \
    'MaxFileSize 60M' \
    'MaxScanSize 120M' \
    'MaxRecursion 32' \
    'MaxFiles 2000' \
    'AlertEncrypted yes' \
    'AlertOLE2Macros yes' \
    'AlertBrokenExecutables yes' \
    'SelfCheck 3600' \
    'ReadTimeout 60' \
    'CommandReadTimeout 30' \
    'MaxThreads 8' \
    'MaxConnectionQueueLength 32' \
    > /etc/clamav/clamd.conf && \
    printf '%s\n' \
    'DatabaseDirectory /var/lib/clamav' \
    'UpdateLogFile /var/log/clamav/freshclam.log' \
    'DatabaseOwner clamav' \
    'DatabaseMirror database.clamav.net' \
    'Checks 2' \
    'CompressLocalDatabase no' \
    'Foreground no' \
    > /etc/clamav/freshclam.conf && \
    printf '%s\n' \
    '#!/bin/sh' \
    'set -eu' \
    'if [ ! -s /var/lib/clamav/main.cvd ] && [ ! -s /var/lib/clamav/main.cld ]; then' \
    '  echo "[pdos-clamav] Downloading initial official ClamAV signature database..."' \
    '  freshclam --stdout --config-file=/etc/clamav/freshclam.conf' \
    'fi' \
    'freshclam -d --config-file=/etc/clamav/freshclam.conf || true' \
    'exec clamd --config-file=/etc/clamav/clamd.conf --foreground=yes' \
    > /usr/local/bin/pdos-clamav-entrypoint.sh && \
    chmod +x /usr/local/bin/pdos-clamav-entrypoint.sh

USER clamav
EXPOSE 3310
HEALTHCHECK --interval=15s --timeout=5s --start-period=180s --retries=10 \
  CMD python3 -c "import socket; s=socket.create_connection(('127.0.0.1', 3310), 3); s.sendall(b'zPING\x00'); assert s.recv(16)==b'PONG\x00'"

ENTRYPOINT ["/usr/local/bin/pdos-clamav-entrypoint.sh"]
