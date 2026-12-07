# VHS (terminal recorder, ships Python 3) + Geist Mono + git (the demo's storefront clone) + rich (usagectl's one
# dependency). Built once with network; run with --network none.
FROM python:3.12.8-slim AS fonts
RUN python -c "import urllib.request as u, tarfile, io; t = tarfile.open(fileobj=io.BytesIO(u.urlopen('https://registry.npmjs.org/geist/-/geist-1.3.1.tgz').read())); [t.extract(m, '/tmp') for m in t.getmembers() if '/GeistMono-' in m.name and m.name.endswith('.ttf')]" \
 && mkdir -p /fonts && find /tmp/package -name 'GeistMono-*.ttf' -exec cp {} /fonts/ \;

FROM ghcr.io/charmbracelet/vhs:v0.8.0
COPY --from=fonts /fonts/ /usr/share/fonts/truetype/geist/
RUN fc-cache -f && fc-list | grep -ci "geist mono"
RUN sed -i 's/\bstable\b/bookworm/g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update && apt-get install -y --no-install-recommends git python3-pip && rm -rf /var/lib/apt/lists/* && git --version
RUN python3 -m pip install --no-cache-dir --break-system-packages rich==15.0.0 && python3 -c "import rich"
