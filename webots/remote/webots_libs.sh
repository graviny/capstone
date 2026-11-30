#!/usr/bin/env bash
# Find system libraries the Webots tarball needs but the machine lacks (e.g. libsndio.so.7) and put them
# into <repo>/.runtime/syslibs without sudo:
#   1. apt-get download <package> + dpkg-deb -x (Debian/Ubuntu; downloading needs no root)
#   2. if that fails and a C compiler exists, an empty stub library with the same soname
#      (Webots only needs it to load; audio backends that would call it are turned off with ALSOFT_DRIVERS)
# Usage: bash webots/remote/webots_libs.sh <webots_home> <syslibs_dir>
# Prints the libraries still missing at the end (none = ok) and writes <syslibs_dir>/report.txt.
set -uo pipefail
WH="$1"
LIBDIR="$2"
mkdir -p "$LIBDIR"
REPORT="$LIBDIR/report.txt"
: > "$REPORT"

webots_paths() {
  find "$WH/lib" -name '*.so*' -printf '%h\n' 2>/dev/null | sort -u | tr '\n' ':'
}

targets() {
  echo "$WH/bin/webots-bin"
  find "$WH/lib/controller" "$WH/lib/webots" -maxdepth 1 -name '*.so*' 2>/dev/null
  find "$WH/lib/webots/qt/plugins/platforms" -name '*.so' 2>/dev/null
}

missing() {
  local paths
  paths="$LIBDIR:$(webots_paths)${LD_LIBRARY_PATH:-}"
  targets | while read -r f; do
    [ -f "$f" ] && LD_LIBRARY_PATH="$paths" ldd "$f" 2>/dev/null | awk '/not found/{print $1}'
  done | sort -u
}

package_for() {  # libsndio.so.7 -> libsndio7.0 (first apt package whose name fits)
  local lib="$1" base
  base="${lib%%.so*}"
  if command -v apt-cache >/dev/null 2>&1; then
    apt-cache search --names-only "^${base}[0-9.]*(t64)?\$" 2>/dev/null | awk '{print $1}' | head -1
  fi
}

from_apt() {  # lib -> copies the library files of its package into LIBDIR
  local lib="$1" pkg tmp
  pkg="$(package_for "$lib")"
  [ -n "$pkg" ] || return 1
  tmp="$(mktemp -d)"
  if (cd "$tmp" && apt-get download "$pkg" >/dev/null 2>&1); then
    local deb
    deb="$(ls "$tmp"/*.deb 2>/dev/null | head -1)"
    if [ -n "$deb" ]; then
      if command -v dpkg-deb >/dev/null 2>&1; then
        dpkg-deb -x "$deb" "$tmp/x"
      else
        (cd "$tmp" && ar x "$deb" && mkdir -p x && tar -xf data.tar.* -C x)
      fi
      find "$tmp/x" -name "${lib%%.so*}.so*" -exec cp -a {} "$LIBDIR"/ \;
    fi
  fi
  rm -rf "$tmp"
  [ -e "$LIBDIR/$lib" ] && echo "$lib: from apt package $pkg" >> "$REPORT"
  [ -e "$LIBDIR/$lib" ]
}

stub() {  # lib -> empty shared library with that soname
  local lib="$1" cc
  cc="$(command -v cc || command -v gcc || true)"
  [ -n "$cc" ] || return 1
  echo 'void wes_stub_placeholder(void) {}' | "$cc" -shared -fPIC -x c - -o "$LIBDIR/$lib" "-Wl,-soname,$lib" 2>/dev/null \
    && echo "$lib: empty stub (no package found)" >> "$REPORT"
}

for round in 1 2 3; do
  libs="$(missing)"
  [ -z "$libs" ] && break
  for lib in $libs; do
    [ -e "$LIBDIR/$lib" ] && continue
    from_apt "$lib" || stub "$lib" || echo "$lib: could not provide" >> "$REPORT"
  done
done
# the Webots launcher may reset LD_LIBRARY_PATH; its own lib/webots is always on it
for f in "$LIBDIR"/lib*.so*; do
  [ -e "$f" ] && cp -an "$f" "$WH/lib/webots/" 2>/dev/null
done
left="$(missing)"
if [ -z "$left" ]; then
  echo "webots libraries: ok" | tee -a "$REPORT"
else
  echo "webots libraries still missing: $left" | tee -a "$REPORT"
fi
cat "$REPORT"
[ -z "$left" ]
