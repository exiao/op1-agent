#!/bin/zsh -f
set -eu
umask 077

root=${0:A:h}
bin_dir="${HOME:?HOME must be set}/.local/bin"
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
launcher="$bin_dir/op1"
skill="$skills_dir/op1"

fail() {
    print -ru2 -- "$1"
    exit 1
}

check_link() {
    if [[ -L "$2" && "$2" -ef "$1" ]]; then
        return 0
    fi
    if [[ -e "$2" || -L "$2" ]]; then
        fail "Refusing to replace $2. Move it aside before installing."
    fi
}

[[ -x "$root/bin/op1" && -f "$root/skill/op1/SKILL.md" ]] ||
    fail "Expected bin/op1 and skill/op1/SKILL.md in $root."
check_link "$root/bin/op1" "$launcher"
check_link "$root/skill/op1" "$skill"
command -v uv >/dev/null || fail "Install uv and run ./install.sh again."

UV_PROJECT_ENVIRONMENT="$root/.venv" uv sync --frozen --directory "$root" --python 3.12
"$root/bin/op1" --help >/dev/null

mkdir -p "$root/sessions" "$root/research" "$bin_dir" "$skills_dir"
install_link() {
    check_link "$1" "$2"
    [[ -L "$2" ]] || ln -sn "$1" "$2"
}
install_link "$root/bin/op1" "$launcher"
install_link "$root/skill/op1" "$skill"

print -r -- "Installed $launcher and $skill"
print -r -- "Try \"$launcher\" --help"
