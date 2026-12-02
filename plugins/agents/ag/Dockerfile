ARG BASE_IMAGE=sanity-gravity:_ubuntu-xfce
FROM ${BASE_IMAGE}

# The browser comes from the desktop layer below (ag requires a display,
# so there is always one): Chrome/chromium, the --no-sandbox wrapper and
# the x-www-browser registration are installed once per desktop rather
# than once per agent. The IDE's own browser integration finds it as
# /usr/bin/google-chrome, the first path its launcher probes, which the
# desktop layer points at the wrapper on both architectures. The browser
# has to be in the container for another reason now: 2.x sign-in ends in
# an antigravity-ide:// deep link back to the IDE, which only resolves for
# a browser running beside it.

# The standalone Antigravity IDE, from the official tarball, pinned by
# version + build id and verified against the sha256 Google publishes for
# that exact artifact.
#
# It replaces an apt install that can no longer work. The repo it used
# (us-central1-apt.pkg.dev, suite antigravity-debian) froze on
# 2026-04-16 with antigravity_1.23.2 as its newest package, and 1.x is
# deprecated: the language-server certificate that build bundles expired
# on 2026-09-04, after which every extension-to-language-server call
# fails in the TLS handshake and the Agent Manager stops answering with
# no error a user can act on. Upstream's position is that 1.x gets no
# fix. There is no 2.x package in any apt or yum repo - 2.x is a tarball
# only. See issue #42.
#
# The IDE's version, its build id and both sums, and agy's version, build
# id and both sums, are pinned in the manifest. agy is the CLI the 2.6+
# IDE runs as its Agent Manager backend. Left to itself the IDE downloads
# it on first use and replaces it in the background, so the image would
# pin the editor and not the agent. An empty value cannot fall back to
# latest: it breaks the download URL or the checksum line.
ARG VERSION
ARG ANTIGRAVITY_IDE_BUILD
ARG ANTIGRAVITY_IDE_SHA256_AMD64
ARG ANTIGRAVITY_IDE_SHA256_ARM64
ARG AGY_VERSION
ARG AGY_BUILD
ARG AGY_SHA512_AMD64
ARG AGY_SHA512_ARM64

COPY rootfs/ /

# The runtime libraries the 1.x deb declared as Depends. A tarball
# declares nothing, so they are named here rather than left to whatever
# the desktop layer below happens to have pulled in - this layer should
# not depend on another layer's transitive dependencies. Ubuntu 24.04
# renamed eight of them with a t64 suffix that Debian 12 does not have,
# so the suffix is set per distro. Then the tools the install itself
# needs: jq patches product.json and the agy extension's settings,
# desktop-file-utils registers the URL handler.
#
# gravity-cli does the install so there is one copy of it: the same
# script runs `ide update` inside a live sandbox, and the wrapper and
# .desktop entries a built image carries are therefore the ones
# tests/plugins/agents/ag/test_gravity_cli.py reads. They used to be written
# twice - here and there - and the two had already drifted apart.
RUN t64=t64; if [ "$(. /etc/os-release && echo "$ID")" = "debian" ]; then t64=; fi \
    && /usr/local/lib/sanity-gravity/retry apt-get update --error-on=any \
    && /usr/local/lib/sanity-gravity/retry apt-get install -y --no-install-recommends \
        ca-certificates desktop-file-utils jq xdg-utils \
        libasound2${t64} libatk-bridge2.0-0${t64} libatk1.0-0${t64} \
        libatspi2.0-0${t64} libcairo2 libcups2${t64} libcurl4${t64} libdbus-1-3 \
        libexpat1 libgbm1 libglib2.0-0${t64} libgtk-3-0${t64} libnspr4 \
        libnss3 libpango-1.0-0 \
        libstdc++6 libudev1 libvulkan1 libx11-6 libxcb1 libxcomposite1 \
        libxdamage1 libxext6 libxfixes3 libxkbcommon0 libxkbfile1 libxrandr2 \
    && apt-get clean && rm -rf /var/lib/apt/lists/* \
    && arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
        amd64) sha="${ANTIGRAVITY_IDE_SHA256_AMD64}" agy_sha="${AGY_SHA512_AMD64}" ;; \
        arm64) sha="${ANTIGRAVITY_IDE_SHA256_ARM64}" agy_sha="${AGY_SHA512_ARM64}" ;; \
        *) echo "unsupported architecture: $arch" >&2; exit 1 ;; \
       esac \
    && /usr/local/bin/gravity-cli ide install \
        "${VERSION}" "${ANTIGRAVITY_IDE_BUILD}" "${sha}" \
    && /usr/local/bin/gravity-cli agy install \
        "${AGY_VERSION}" "${AGY_BUILD}" "${agy_sha}"
