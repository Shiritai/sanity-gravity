# Default is unused; always overridden by --build-arg. Set to suppress Docker warning.
ARG BASE_IMAGE=ubuntu:24.04
FROM ${BASE_IMAGE}

# Gemini CLI Agent Layer
# Installs Node.js LTS and Google Gemini CLI

# Install Node.js 22 LTS via NodeSource. Its setup script installs its
# prerequisites and adds the repository, so it goes through the retry as
# a whole; its own apt-get update only warns on a missed index, hence
# the update after it.
RUN curl -fsSL --retry 5 -o /tmp/nodesource_setup.sh https://deb.nodesource.com/setup_22.x && \
    /usr/local/lib/sanity-gravity/retry bash /tmp/nodesource_setup.sh && \
    rm /tmp/nodesource_setup.sh && \
    /usr/local/lib/sanity-gravity/retry apt-get update --error-on=any && \
    /usr/local/lib/sanity-gravity/retry apt-get install -y --no-install-recommends nodejs && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Install Gemini CLI globally, then patch npm's bundled picomatch (CVE-2026-33671)
ARG PICOMATCH_VERSION
RUN npm install -g @google/gemini-cli && \
    cd /usr/lib/node_modules/npm/node_modules/picomatch && \
    npm pack "picomatch@${PICOMATCH_VERSION}" && \
    tar xzf "picomatch-${PICOMATCH_VERSION}.tgz" --strip-components=1 && \
    rm "picomatch-${PICOMATCH_VERSION}.tgz" && \
    npm cache clean --force

COPY rootfs/ /
