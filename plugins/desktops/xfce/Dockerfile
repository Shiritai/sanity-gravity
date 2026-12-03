ARG BASE_IMAGE=sanity-gravity:_ubuntu
FROM ${BASE_IMAGE}

# Install XFCE4 and Desktop Utilities
RUN /usr/local/lib/sanity-gravity/retry apt-get update --error-on=any \
    && /usr/local/lib/sanity-gravity/retry apt-get install -y --no-install-recommends \
    xfce4 \
    xfce4-terminal \
    xfce4-taskmanager \
    xfce4-screenshooter \
    xfce4-notifyd \
    xfce4-clipman-plugin \
    xfce4-whiskermenu-plugin \
    thunar-archive-plugin \
    dbus \
    dbus-x11 \
    # gvfs: backs Thunar's Places "Computer" entry (computer:///) over
    # D-Bus; without it GIO has no backend for the scheme. Base package
    # only, not gvfs-backends/gvfs-fuse (smb/nfs/mtp/... this container
    # never uses) -- udisks2 comes along as gvfs's own hard dependency.
    gvfs \
    x11-utils \
    x11-xserver-utils \
    x11-apps \
    xdotool \
    mesa-utils \
    fonts-noto-cjk \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# The in-container browser: Chrome on amd64, chromium on arm64, wrapped
# so it starts without its own sandbox and registered as x-www-browser.
# Every desktop runs the same recipe out of the base image -- a plugin
# builds with its own directory as the build context, so the base layer's
# rootfs is the only place three Dockerfiles can share a file.
RUN /usr/local/lib/sanity-gravity/install-browser.sh

RUN printf '%s\n' '#!/bin/sh' 'exec startxfce4' > /usr/local/bin/desktop-session \
    && chmod +x /usr/local/bin/desktop-session
