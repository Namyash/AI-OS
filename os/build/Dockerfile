# Pinned-by-tag builder image for the Private AI OS live ISO. Release builds should pin the base by digest
# (see docs/development/DEVELOPMENT.md) and set PAI_SNAPSHOT for reproducible package sets.
ARG DEBIAN_TAG=trixie-slim

# ---- The program that runs AI models: llama.cpp, and of it only llama-server (docs/architecture/LOCAL_AI_DESIGN.md) ----
# Debian 13 does not have it, so it is compiled here, in a stage of its own: Docker does it again only when something in this
# stage changes (it takes up to half an hour).
FROM debian:${DEBIAN_TAG} AS engine
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates cmake dpkg-dev g++ ninja-build \
    && rm -rf /var/lib/apt/lists/*

# To change the version, change these three (LOCAL_AI_DESIGN.md, "Keeping the engine up to date"). Docker compares the archive with
# the checksum and stops when it is another one. The commit is only what `llama-server --version` says.
ARG LLAMA_VERSION=1.2.0
ARG LLAMA_SHA256=37b7738ab4410424bc0534720c39b9cfd0157f2ee99f971b2428f512c386f895
ARG LLAMA_COMMIT=7b923e60af99
ADD --checksum=sha256:${LLAMA_SHA256} \
    https://github.com/ggml-org/llama.cpp/archive/refs/tags/v${LLAMA_VERSION}.tar.gz /llama.tar.gz

# From here on without a network: whatever a build script would like to download, it cannot. The options, line by line:
# - a clean version number instead of one made up from a git repository that is not there
# - only the server: no examples, tests, combined program; its web page (which would be downloaded), the encryption for network
#   connections and the "connect" tool (which downloads a program) stay out
# - one calculating part for each generation of processors, chosen when it starts, instead of one for the computer that builds
# Hardened like Debian's own programs, and with checks in the C++ library that end the program instead of letting it read or
# write beyond a list, because it reads files that come from strangers. Half of these options are in CPPFLAGS, which cmake does
# not know, so they are handed over with the others. -g (debugging) would make it ten times larger.
RUN --network=none mkdir /llama && tar -xzf /llama.tar.gz -C /llama --strip-components=1 && cd /llama \
    && export DEB_BUILD_MAINT_OPTIONS=hardening=+all DEB_CFLAGS_MAINT_STRIP=-g DEB_CXXFLAGS_MAINT_STRIP=-g \
        DEB_CPPFLAGS_MAINT_APPEND=-D_GLIBCXX_ASSERTIONS \
    && eval "$(dpkg-buildflags --export=sh)" \
    && export CFLAGS="$CFLAGS $CPPFLAGS" CXXFLAGS="$CXXFLAGS $CPPFLAGS" \
    && cmake -S . -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
        -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DCMAKE_INSTALL_RPATH='$ORIGIN' \
        -DLLAMA_BUILD_IS_DEV=OFF -DLLAMA_BUILD_NUMBER=0 -DLLAMA_BUILD_COMMIT=${LLAMA_COMMIT} \
        -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_APP=OFF \
        -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_CONNECT=OFF -DLLAMA_OPENSSL=OFF \
        -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_OPENMP=OFF -DGGML_CCACHE=OFF \
    && variants=$(ninja -C /build -t targets all | sed -n 's/^\(ggml-cpu-[a-z0-9_.]*\): phony$/\1/p') \
    && ninja -C /build llama-server $variants

# What goes on the image: the program, its libraries (each once, under the name it is looked up by; no links), and the licences of
# the engine and of all code of others that is compiled into it: the licence files, and in NOTICES every comment that names a
# copyright holder in the files the compiler says it has read. Then two proofs: the checks asked for above are really in there (an
# option that does not arrive is lost without a word), and the parts for the 14 kinds of processors as well (the engine only looks
# for one when it loads a model). Last, the program starts.
RUN --network=none mkdir -p /engine/licenses && cd /build/bin \
    && install -m 0755 llama-server /engine/ \
    && for library in *.so*; do \
        [ -L "$library" ] && continue; \
        name=$(objdump -p "$library" | awk '/SONAME/ { print $2 }'); \
        install -m 0644 "$library" "/engine/${name:-$library}"; \
    done \
    && strip --strip-unneeded /engine/llama-server /engine/*.so* \
    && cd /llama && find LICENSE licenses vendor -type f -iname 'license*' -exec cp --parents -t /engine/licenses {} + \
    && ninja -C /build -t deps | grep -o '/llama/[^ ]*' | sort -u | xargs awk ' \
        function keep(text) { if (tolower(text) ~ /copyright/ && !seen[text]++) printf "%s\n%s\n", file, text }; \
        FNR == 1 { keep(comment); comment = ""; inside = 0; file = FILENAME }; \
        /^[ \t]*\/\*/ { inside = 1 }; \
        inside || /^[ \t]*\/\// { comment = comment $0 "\n"; if (/\*\//) inside = 0; next }; \
        { keep(comment); comment = "" }; \
        END { keep(comment) }' > /engine/licenses/NOTICES && [ -s /engine/licenses/NOTICES ] \
    && for library in libggml-base.so.1 libllama.so.1 libllama-common.so.1 libllama-server-impl.so; do \
        for check in '_chk$' glibcxx_assert_fail; do \
            objdump -T "/engine/$library" | grep -q "$check" || { echo "$library was compiled without $check"; exit 1; }; \
        done; \
    done \
    && [ "$(ls /engine/libggml-cpu-*.so | wc -l)" -ge 14 ] \
    && /engine/llama-server --version

# ---- The tools of the builder ---------------------------------------------------------------------------------------
# A stage of their own, so that a test that only needs these does not wait for the engine to be compiled.
# nodejs and npm are Debian's own (Node 20.19 and npm 9.2 on Debian 13, which the frontend is verified against): they
# build the production UI (build-frontend.sh) and are not part of the image.
FROM debian:${DEBIAN_TAG} AS tools

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        live-build debootstrap squashfs-tools xorriso mtools dosfstools cpio rsync zstd xz-utils \
        isolinux syslinux-common syslinux-utils grub-pc-bin grub-efi-amd64-bin \
        ca-certificates debian-archive-keyring \
        nodejs npm \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work

# ---- The builder: the tools and the engine --------------------------------------------------------------------------
FROM tools
# in-container-build.sh hands it to assemble-config.sh, which puts it on the image at /usr/lib/pai/llama.
COPY --from=engine /engine /engine
