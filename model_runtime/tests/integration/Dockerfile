# Debian 13 with systemd as its first process and the engine where the image has it. run.sh builds it.
ARG ENGINE
FROM ${ENGINE} AS engine

FROM debian:trixie-slim AS service
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        curl dbus iproute2 procps python3 python3-pydantic qemu-user systemd systemd-sysv util-linux \
    && rm -rf /var/lib/apt/lists/*
# The container has the rights of the computer it runs on, so what would change that computer stays off: kernel settings, a login
# on its first screen, programs for foreign processors.
RUN systemctl mask systemd-sysctl.service systemd-binfmt.service getty@tty1.service console-getty.service
COPY --from=engine /engine /usr/lib/pai/llama
# How published models want a conversation to be written down, as the engine's own tests have it: text files.
COPY --from=engine /llama/models/templates/*.jinja /rules/
CMD ["/sbin/init"]

# For download_in_container.py: the firewall, the resolver, and the authorities that vouch for hosts, as on the image.
FROM service AS download
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates nftables systemd-resolved \
    && rm -rf /var/lib/apt/lists/*

# For fit.sh: the engine's own test program, which can write a tiny model of every kind it knows; every_kind.cpp, which
# includes it to make these models wider, for which one line of it has to be changed; the engine's list of the ways in
# which weights are packed; and the dictionaries of published models, which its source brings along.
FROM engine AS kinds
RUN --network=none cmake -S /llama -B /build -DLLAMA_BUILD_TESTS=ON && ninja -C /build test-llama-archs
COPY every_kind.cpp /llama/tests/
RUN --network=none cd /llama/tests && place='^    uint32_t n_head_kv = n_head;$' && [ "$(grep -c "$place" test-llama-archs.cpp)" = 1 ] \
    && sed -i "s/$place/    n_embd *= WIDER, n_head *= WIDER, n_ff *= WIDER;\n&/" test-llama-archs.cpp \
    && g++ -std=c++17 -O1 -I../include -I../common -I../ggml/include -I../src -I../vendor every_kind.cpp \
        -o /build/bin/every-kind -L/build/bin -lllama -lllama-common -lggml -lggml-base '-Wl,-rpath,$ORIGIN'

FROM service AS fit
COPY --from=kinds /build/bin/test-llama-archs /build/bin/every-kind /usr/lib/pai/llama/
COPY --from=engine /llama/gguf-py/gguf/constants.py /engine/constants.py
COPY --from=engine /llama/models/*.gguf /engine/dictionaries/
