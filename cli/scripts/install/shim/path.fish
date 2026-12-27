#!/usr/bin/env fish
# QWAN PATH integration helper for fish.
# Marked block: # >>> qwan-studio >>> ... # <<< qwan-studio <<<
# Source this file to use qwan_studio_path_init [prefix-or-bin].

function qwan_studio_path_init
    set -l target
    if test (count $argv) -ge 1
        set target $argv[1]
    else if set -q QWAN_PREFIX; and test -n "$QWAN_PREFIX"
        set target $QWAN_PREFIX
    else
        set target "$HOME/.local"
    end
    set -l bin $target
    if not string match -q '*/bin' -- "$target"
        set bin "$target/bin"
    end
    if test -d "$bin"; and not contains -- "$bin" $PATH
        set -gx PATH $bin $PATH
    end
end

if test (count $argv) -gt 0
    set -l lookup (status -f)
    set -l here (dirname -- "$lookup")
    exec sh "$here/path.sh" --shell fish $argv
end
