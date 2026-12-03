# Default is unused; always overridden by --build-arg. Set to suppress Docker warning.
ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# Upstream's debs are not interchangeable across distro codenames; a pair
# with no pinned sum must stop the build rather than install the wrong one.
# GitHub's release download sometimes answers with a short error page:
# -f fails the download on it instead of handing the page to sha256sum,
# and --retry repeats a timeout or a 408/429/5xx, backing off 1 s to 16 s.
ARG VERSION
ARG KASM_SHA256_UBUNTU_NOBLE_AMD64
ARG KASM_SHA256_UBUNTU_NOBLE_ARM64
ARG KASM_SHA256_DEBIAN_BOOKWORM_AMD64
ARG KASM_SHA256_DEBIAN_BOOKWORM_ARM64
RUN arch=$(dpkg --print-architecture); \
    os=$(. /etc/os-release && echo "${ID}:${VERSION_CODENAME}"); \
    case "${os}/${arch}" in \
        ubuntu:noble/amd64)    sha256="${KASM_SHA256_UBUNTU_NOBLE_AMD64}" ;; \
        ubuntu:noble/arm64)    sha256="${KASM_SHA256_UBUNTU_NOBLE_ARM64}" ;; \
        debian:bookworm/amd64) sha256="${KASM_SHA256_DEBIAN_BOOKWORM_AMD64}" ;; \
        debian:bookworm/arm64) sha256="${KASM_SHA256_DEBIAN_BOOKWORM_ARM64}" ;; \
        *) echo "no pinned KasmVNC deb for '${os}/${arch}'" >&2; exit 1 ;; \
    esac; \
    deb="kasmvncserver_${os%%:*}_${os#*:}_${VERSION}_${arch}.deb" && \
    curl -fL --retry 5 -O "https://github.com/kasmtech/KasmVNC/releases/download/v${VERSION}/${deb}" && \
    echo "${sha256}  ${deb}" | sha256sum -c - && \
    /usr/local/lib/sanity-gravity/retry apt-get update --error-on=any && \
    /usr/local/lib/sanity-gravity/retry apt-get install -y "./${deb}" ssl-cert && \
    rm "${deb}" && \
    rm -f /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Add Supervisor Config for Kasm
COPY supervisord.conf /etc/supervisor/conf.d/kasm.conf

# Inject entrypoint hooks
COPY rootfs/ /

# Add Kasm Startup Script
COPY startup.sh /usr/local/bin/kasm-startup.sh
RUN chmod +x /usr/local/bin/kasm-startup.sh

# Expose Port 8444
EXPOSE 8444
