#!/usr/bin/env bash
# H-4 qualification probe of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION (slice S6).
#
# A re-runnable *qualification script*: not product code, not packaged, not
# part of the required suite, and its results are untrusted observations of
# the host it runs on -- never Coordinator-trusted evidence. It reproduces
# the operator's H-4 probe: a real Cargo under a real `bwrap` view with a
# read-only prepared Cargo home and a work-area target directory, offline,
# then the same CARGO_HOME with `--locked` on the host.
#
# The view mirrors WFC's generated one: /usr read-only with the /bin family,
# the narrow /etc entries, a private tmpfs /tmp, the toolchain, the Cargo
# home (and any extra store path) and the repository read-only at their own
# paths, a fresh work directory bound writable at /tmp/s, `--remount-ro /`,
# `--unshare-pid`, and an explicit environment (`env -i`).
#
# Run: WFC_H4_TOOLCHAIN=... WFC_H4_CARGO_HOME=... WFC_H4_REPOSITORY=... \
#      WFC_H4_WORK=... bash scripts/qualification/h4_cargo_probe.sh
#
# Inputs (environment variables; the script skips with exit 77 and a SKIP
# line naming the first missing one):
#   WFC_H4_TOOLCHAIN   directory whose bin/ holds cargo, rustc, rustfmt, clippy
#   WFC_H4_CARGO_HOME  the prepared Cargo home: config.toml selecting the
#                      vendored directory source, and the vendored crates
#   WFC_H4_REPOSITORY  a consumer checkout with a committed Cargo.lock
#   WFC_H4_WORK        an existing directory; each run creates a fresh
#                      subdirectory in it and leaves it for inspection
# Optional:
#   WFC_H4_EXTRA_RO    ':'-separated further read-only paths (for example a
#                      vendor directory that lies beside the Cargo home)
#   WFC_H4_LINKER      the linker for the host target inside the view
#                      (default /usr/bin/gcc; /usr/bin/cc is usually a link
#                      through /etc/alternatives, which the view lacks)
#
# Steps, each reported PASS or FAIL:
#   view: cargo fmt --check; cargo build/test --offline --locked;
#         cargo clippy --offline --locked --all-targets -- -D warnings;
#         a write into CARGO_HOME fails (read-only store)
#   lock: inside the view, with an empty writable Cargo.lock bound over the
#         committed one, `cargo generate-lockfile --offline`; the result must
#         be byte-identical to the committed lockfile
#   host: with the same CARGO_HOME, `cargo build --offline --locked` in the
#         checkout leaves Cargo.lock unchanged
# Exit status: 0 when every step passes, 1 when one fails, 77 when skipped.
set -euo pipefail

skip() { echo "SKIP: $*" >&2; exit 77; }

require_path() {
  local name=$1
  local value=${!name:-}
  [ -n "$value" ] || skip "$name is not set"
  [ -e "$value" ] || skip "$name does not exist: $value"
}

command -v bwrap >/dev/null 2>&1 || skip "bwrap is not available on this host"
require_path WFC_H4_TOOLCHAIN
require_path WFC_H4_CARGO_HOME
require_path WFC_H4_REPOSITORY
require_path WFC_H4_WORK

toolchain=$(realpath "$WFC_H4_TOOLCHAIN")
cargo_home=$(realpath "$WFC_H4_CARGO_HOME")
repository=$(realpath "$WFC_H4_REPOSITORY")
linker=${WFC_H4_LINKER:-/usr/bin/gcc}
[ -x "$toolchain/bin/cargo" ] || skip "no executable cargo under $toolchain/bin"
[ -x "$toolchain/bin/rustc" ] || skip "no executable rustc under $toolchain/bin"
[ -f "$cargo_home/config.toml" ] || skip "the Cargo home has no config.toml: $cargo_home"
[ -f "$repository/Cargo.lock" ] || skip "the consumer checkout has no committed Cargo.lock: $repository"
work=$(mktemp -d "$(realpath "$WFC_H4_WORK")/h4.XXXXXX")
mkdir -p "$work/view/home"

extra_ro=()
if [ -n "${WFC_H4_EXTRA_RO:-}" ]; then
  IFS=: read -r -a extra_entries <<< "$WFC_H4_EXTRA_RO"
  for entry in "${extra_entries[@]}"; do
    [ -n "$entry" ] || continue
    [ -e "$entry" ] || skip "WFC_H4_EXTRA_RO names a missing path: $entry"
    real=$(realpath "$entry")
    extra_ro+=(--ro-bind "$real" "$real")
  done
fi

host_triple=$("$toolchain/bin/rustc" -vV | sed -n 's/^host: //p')
linker_variable="CARGO_TARGET_$(printf '%s' "$host_triple" | tr '[:lower:]-' '[:upper:]_')_LINKER"

system_view=(--dev /dev --proc /proc --unshare-pid --new-session --ro-bind /usr /usr)
for path in /bin /sbin /lib /lib64; do
  if [ -L "$path" ]; then
    system_view+=(--symlink "$(readlink "$path")" "$path")
  elif [ -e "$path" ]; then
    system_view+=(--ro-bind "$path" "$path")
  fi
done
for path in /etc/resolv.conf /etc/hosts /etc/nsswitch.conf /etc/ssl/certs /etc/passwd; do
  if [ -e "$path" ]; then
    system_view+=(--ro-bind "$path" "$path")
  fi
done

# view WORKDIR [extra bwrap arguments --] COMMAND...
view() {
  local scratch=$1
  shift
  local binds=()
  while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do
    binds+=("$1")
    shift
  done
  shift
  bwrap --die-with-parent "${system_view[@]}" --tmpfs /tmp \
    --ro-bind "$toolchain" "$toolchain" --ro-bind "$cargo_home" "$cargo_home" "${extra_ro[@]}" \
    --ro-bind "$repository" "$repository" "${binds[@]}" \
    --bind "$scratch" /tmp/s --remount-ro / --chdir "$repository" \
    env -i PATH="$toolchain/bin:/usr/bin:/bin" HOME=/tmp/s/home TMPDIR=/tmp/s \
      CARGO_HOME="$cargo_home" CARGO_NET_OFFLINE=true CARGO_TARGET_DIR=/tmp/s/target \
      "$linker_variable=$linker" "$@"
}

failures=0
step() {
  local label=$1
  shift
  if "$@" >"$work/$label.log" 2>&1; then
    echo "PASS $label"
  else
    echo "FAIL $label (see $work/$label.log)"
    failures=$((failures + 1))
  fi
}

refuses_write() {
  ! view "$work/view" -- /usr/bin/touch "$cargo_home/wfc-h4-write-probe"
}

# Functions run by `step` execute in a condition, where `set -e` does not
# apply: every failing command returns explicitly.
lockfile_regenerates_identically() {
  mkdir -p "$work/lock/home" || return 1
  : > "$work/lock/Cargo.lock" || return 1
  view "$work/lock" --bind "$work/lock/Cargo.lock" "$repository/Cargo.lock" -- \
    "$toolchain/bin/cargo" generate-lockfile --offline || return 1
  cmp "$work/lock/Cargo.lock" "$repository/Cargo.lock"
}

host_build_keeps_the_lockfile() {
  local before after
  before=$(sha256sum "$repository/Cargo.lock") || return 1
  (cd "$repository" && PATH="$toolchain/bin:$PATH" CARGO_HOME="$cargo_home" CARGO_NET_OFFLINE=true \
    CARGO_TARGET_DIR="$work/host-target" "$toolchain/bin/cargo" build --offline --locked) || return 1
  after=$(sha256sum "$repository/Cargo.lock") || return 1
  [ "$before" = "$after" ]
}

{
  echo "H-4 probe (untrusted observation): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "host: $(uname -srm); bwrap: $(bwrap --version 2>&1 | head -n 1)"
  echo "cargo: $("$toolchain/bin/cargo" --version); target: $host_triple; linker: $linker_variable=$linker"
  echo "work: $work"
}
step view-fmt view "$work/view" -- "$toolchain/bin/cargo" fmt --check
step view-build view "$work/view" -- "$toolchain/bin/cargo" build --offline --locked
step view-test view "$work/view" -- "$toolchain/bin/cargo" test --offline --locked
step view-clippy view "$work/view" -- "$toolchain/bin/cargo" clippy --offline --locked --all-targets -- -D warnings
step view-cargo-home-read-only refuses_write
step lock-regenerates-identically lockfile_regenerates_identically
step host-locked-build-keeps-lockfile host_build_keeps_the_lockfile
if [ "$failures" -eq 0 ]; then
  echo "H-4 probe: every step passed"
  exit 0
fi
echo "H-4 probe: $failures step(s) failed"
exit 1
