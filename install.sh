#!/usr/bin/env bash
# Links the configs in this repo into $HOME, or removes those links again.
# Must keep working on bash 3.2, the version macOS ships. Test: python3 test.py

# `sh install.sh` is dash on many Linux systems, so switch to bash.
[ -n "${BASH_VERSION:-}" ] || exec bash "$0" "$@"
set -euo pipefail
unset CDPATH

die() { printf 'install.sh: %s\n' "$1" >&2; exit "${2:-1}"; }

[[ "${HOME:-}" == /* && -d "$HOME" ]] || die 'HOME is not set to a folder'
[[ "$EUID" != 0 || -z "${SUDO_USER:-}" ]] || die 'run this without sudo'

# XDG paths must be absolute; anything else is ignored.
CONFIG="${XDG_CONFIG_HOME:-}"
[[ "$CONFIG" == /* ]] || CONFIG="$HOME/.config"

SCRIPT_PATH="${BASH_SOURCE[0]:-}" # empty when piped into bash

# ── Symlink table ─────────────────────────────────────────────────────────────
# Format: "repo_subpath|target_path"
# To add a new tool: append one line to the right array, nothing else needed.

SYMLINKS=(
  "zsh/.zshrc|$HOME/.zshrc"
  "tmux/.tmux.conf|$HOME/.tmux.conf"
  "wezterm/.wezterm.lua|$HOME/.wezterm.lua"
  "nvim|$CONFIG/nvim"
)

# Ghostty reads config.ghostty from Application Support on macOS (loaded after
# the XDG path, so it would override it) and from XDG on Linux.
MACOS_SYMLINKS=(
  "ghostty/config.ghostty|$HOME/Library/Application Support/com.mitchellh.ghostty/config.ghostty"
)

LINUX_SYMLINKS=(
  "ghostty/config.ghostty|$CONFIG/ghostty/config.ghostty"
)

# Links that older versions of this script created. The next install or unlink
# removes them, but only if they still point into this repo.
DEPRECATED_SYMLINKS=(
  "$CONFIG/ghostty/config"
)

# ── Helpers ───────────────────────────────────────────────────────────────────

if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  BOLD=$'\033[1m'; DIM=$'\033[2m'; RESET=$'\033[0m'
  CYAN=$'\033[36m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
else
  BOLD=''; DIM=''; RESET=''; CYAN=''; GREEN=''; YELLOW=''
fi

usage() {
  cat <<'USAGE'
Usage: ./install.sh [--unlink] [--yes]

  (no options)   choose configs interactively
  --unlink       remove links instead of creating them (alias: --uninstall)
  -y, --yes      apply to every config without asking
  -h, --help     show this help

Real files and folders are never deleted or replaced. If one is in the way, it
is kept and reported. Unlinking only removes links to this repo's files.
USAGE
}

# Shows $HOME as ~.
short_path() {
  case "$1" in
    "$HOME"/*) printf '~%s' "${1#"$HOME"}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# The folder this script is in, even when started through a symlink.
script_dir() {
  local path="$SCRIPT_PATH" link

  if [[ -z "$path" ]]; then
    printf '%s' "$HOME/.dotverse"
    return
  fi
  while [[ -L "$path" ]]; do
    link="$(readlink "$path")"
    [[ "$link" == /* ]] || link="$(dirname "$path")/$link"
    path="$link"
  done
  cd "$(dirname "$path")" && pwd
}

SAVED_STTY=''
CLONE_TMP=''

# Runs on every exit, so neither the terminal nor a half-made clone is left over.
cleanup() {
  close_screen
  if [[ -n "$CLONE_TMP" ]]; then
    rm -rf "$CLONE_TMP"
    CLONE_TMP=''
  fi
}

# ── Links ─────────────────────────────────────────────────────────────────────

# linked   a symlink to our file
# missing  nothing there
# foreign  a symlink to something else, possibly broken
# blocked  a real file or folder
# inside   our own file, reached through a symlinked parent folder
link_state() {
  local source="$1" target="$2"

  if [[ -L "$target" ]]; then
    if [[ "$(readlink "$target")" == "$source" || "$target" -ef "$source" ]]; then
      printf 'linked'
    else
      printf 'foreign'
    fi
  elif [[ "$target" -ef "$source" ]]; then
    printf 'inside'
  elif [[ -e "$target" ]]; then
    printf 'blocked'
  else
    printf 'missing'
  fi
}

# Works out what MODE can do with a config. Sets:
#   KIND      can (selectable), done, problem or none
#   TEXT      what will happen, or why nothing can
#   TEXT_OFF  the same for a selectable row that is not selected
inspect() {
  local source="$1" target="$2" state what='file' link='link to'

  state="$(link_state "$source" "$target")"
  [[ -d "$target" ]] && what='folder'
  if [[ "$state" == foreign ]]; then
    [[ -e "$target" ]] || link='broken link to'
    link="$link $(short_path "$(readlink "$target")")"
  fi

  TEXT_OFF=''
  if [[ "$MODE" == install ]]; then
    if [[ ! -e "$source" ]]; then
      KIND=problem; TEXT="missing from repo"
      return
    fi
    case "$state" in
      linked|inside) KIND=done; TEXT='already linked' ;;
      missing) KIND=can; TEXT='will link'; TEXT_OFF='skip' ;;
      foreign) KIND=can; TEXT="will replace a $link"; TEXT_OFF='skip' ;;
      blocked) KIND=problem; TEXT="can't link: a real $what is already there" ;;
    esac
  else
    case "$state" in
      linked) KIND=can; TEXT='will remove link'; TEXT_OFF='keep' ;;
      missing) KIND=none; TEXT='not linked' ;;
      foreign) KIND=none; TEXT="not ours: $link" ;;
      blocked) KIND=none; TEXT="not ours: a real $what" ;;
      inside) KIND=none; TEXT='kept: its parent folder is the link' ;;
    esac
  fi
}

# Links target to source. On failure sets ERROR and puts an old link back.
make_link() {
  local source="$1" target="$2" old='' parent

  parent="$(dirname "$target")"
  if ! mkdir -p "$parent" 2>/dev/null; then
    ERROR="could not create the folder $(short_path "$parent")"
    return 1
  fi
  if [[ -L "$target" ]]; then
    old="$(readlink "$target")"
    if ! rm -f "$target" 2>/dev/null; then
      ERROR="could not replace $(short_path "$target")"
      return 1
    fi
  fi
  if ! ln -s "$source" "$target" 2>/dev/null ||
    [[ "$(link_state "$source" "$target")" != linked ]]; then
    ERROR="could not create $(short_path "$target")"
    if [[ -n "$old" && ! -L "$target" && ! -e "$target" ]]; then
      ln -s "$old" "$target" 2>/dev/null || ERROR="$ERROR (it linked to $old)"
    fi
    return 1
  fi
}

# ── Results ───────────────────────────────────────────────────────────────────

FAILED=0
CHANGED_LINES=()
OTHER_LINES=()

changed() { CHANGED_LINES+=("$(printf '    %s✓%s %-9s  %s' "$GREEN" "$RESET" "$1" "$2")"); }
kept()    { OTHER_LINES+=("$(printf '    %s- %-9s  %s%s' "$DIM" "$1" "$2" "$RESET")"); }
problem() {
  local line extra
  line="$(printf '    %s!%s %-9s  %s' "$YELLOW" "$RESET" "$1" "$2")"
  shift 2
  for extra in "$@"; do
    line="$line"$'\n'"$(printf '%17s%s' '' "$extra")"
  done
  OTHER_LINES+=("$line")
  FAILED=$((FAILED + 1))
}

print_group() {
  local title="$1"
  shift
  (($#)) || return 0
  printf '\n  %s%s%s\n' "$BOLD" "$title" "$RESET"
  printf '%s\n' "$@"
}

# Applies MODE to every entry whose PICKED flag is set. States are checked again
# here because files can change while the picker is open.
apply() {
  local i entry src source target name old summary
  local count=0 already=0 skipped=0 kept_count=0 zsh_unlinked=false

  for i in "${!ENTRIES[@]}"; do
    entry="${ENTRIES[$i]}"
    src="${entry%%|*}"
    target="${entry#*|}"
    source="$DOTVERSE/$src"
    name="${src%%/*}"
    inspect "$source" "$target"

    case "$KIND" in
      done) already=$((already + 1)) ;;
      problem)
        if [[ -e "$source" ]]; then
          problem "$name" "${TEXT#can\'t link: }:" "$(short_path "$target")" \
            'Move or delete it, then run ./install.sh again.'
        else
          problem "$name" "$TEXT: $(short_path "$source")"
        fi
        ;;
      none)
        if [[ "$TEXT" == 'not linked' ]]; then
          already=$((already + 1))
        else
          kept "$name" "$TEXT"
          kept_count=$((kept_count + 1))
        fi
        ;;
      can)
        if ((!PICKED[i])); then
          skipped=$((skipped + 1))
        elif [[ "$MODE" == install ]]; then
          old=''
          if [[ -L "$target" ]]; then old="   (was: $(short_path "$(readlink "$target")"))"; fi
          if make_link "$source" "$target"; then
            changed "$name" "$(short_path "$target")$old"
            count=$((count + 1))
          else
            problem "$name" "$ERROR"
          fi
        elif rm -f "$target" 2>/dev/null && [[ ! -L "$target" ]]; then
          changed "$name" "$(short_path "$target")"
          count=$((count + 1))
          if [[ "$name" == zsh ]]; then zsh_unlinked=true; fi
        else
          problem "$name" "could not remove $(short_path "$target")"
        fi
        ;;
    esac
  done
  remove_deprecated

  if [[ "$MODE" == install ]]; then
    print_group 'Linked' "${CHANGED_LINES[@]+"${CHANGED_LINES[@]}"}"
    print_group 'Not linked' "${OTHER_LINES[@]+"${OTHER_LINES[@]}"}"
    summary="$count linked"
    ((already)) && summary="$summary, $already already linked"
  else
    print_group 'Unlinked' "${CHANGED_LINES[@]+"${CHANGED_LINES[@]}"}"
    print_group 'Kept' "${OTHER_LINES[@]+"${OTHER_LINES[@]}"}"
    summary="$count unlinked"
    ((already)) && summary="$summary, $already not linked"
  fi
  ((skipped)) && summary="$summary, $skipped skipped"
  ((kept_count)) && summary="$summary, $kept_count kept"
  if ((FAILED == 1)); then
    summary="$summary, 1 needs your attention"
  elif ((FAILED)); then
    summary="$summary, $FAILED need your attention"
  fi
  if [[ "$MODE" == install ]] && ((already == ${#ENTRIES[@]})); then
    summary='Everything is already linked'
  elif [[ "$MODE" == unlink ]] && ((already == ${#ENTRIES[@]})); then
    summary='Nothing to unlink'
  fi
  printf '\n  %s%s%s\n' "$BOLD" "$summary" "$RESET"

  if [[ "$zsh_unlinked" == true && -d "$(zsh_dir)" ]]; then
    printf '  %soh-my-zsh is still in %s%s\n' "$DIM" "$(short_path "$(zsh_dir)")" "$RESET"
  fi
}

remove_deprecated() {
  local target

  for target in "${DEPRECATED_SYMLINKS[@]+"${DEPRECATED_SYMLINKS[@]}"}"; do
    if [[ -L "$target" && "$(readlink "$target")" == "$DOTVERSE"/* ]] &&
      rm -f "$target" 2>/dev/null; then
      printf '\n  %sRemoved an old link: %s%s\n' "$DIM" "$(short_path "$target")" "$RESET"
    fi
  done
}

# ── Picker ────────────────────────────────────────────────────────────────────
# Reads ENTRIES; sets MODE and PICKED. Fails if cancelled.

KINDS=()
TEXTS=()
TEXTS_OFF=()
PICKED=()
CURSOR=0
KEY=''

# bash 3.2 only accepts whole seconds. This only delays a lone Esc press.
if ((BASH_VERSINFO[0] >= 4)); then ESC_TIMEOUT=0.1; else ESC_TIMEOUT=1; fi

open_screen() {
  SAVED_STTY="$(stty -g)"
  trap '' TSTP
  # Throw away keys typed before the picker was visible: an early Enter would
  # otherwise confirm it unseen.
  stty -echo -icanon min 0 time 0
  dd bs=1024 count=1 >/dev/null 2>&1 || true
  stty min 1
  # Alternate screen, cursor hidden, long lines cut off instead of wrapped.
  printf '\033[?1049h\033[?25l\033[?7l'
}

close_screen() {
  [[ -n "$SAVED_STTY" ]] || return 0
  printf '\033[?7h\033[?25h\033[?1049l'
  stty "$SAVED_STTY" || true
  SAVED_STTY=''
  trap - TSTP
}

# Reads the state of every config and selects all that MODE can act on.
load_rows() {
  local i entry

  for i in "${!ENTRIES[@]}"; do
    entry="${ENTRIES[$i]}"
    inspect "$DOTVERSE/${entry%%|*}" "${entry#*|}"
    KINDS[i]="$KIND"
    TEXTS[i]="$TEXT"
    TEXTS_OFF[i]="$TEXT_OFF"
    PICKED[i]=0
    if [[ "$KIND" == can ]]; then PICKED[i]=1; fi
  done
}

# How many rows are selectable, and how many of those are selected.
count_rows() {
  local i
  SELECTABLE=0
  SELECTED=0
  for i in "${!KINDS[@]}"; do
    if [[ "${KINDS[$i]}" == can ]]; then SELECTABLE=$((SELECTABLE + 1)); fi
    SELECTED=$((SELECTED + PICKED[i]))
  done
}

draw_row() {
  local i="$1" name pointer=' ' mark text color="$DIM"

  name="${ENTRIES[$i]%%/*}"
  name="${name%%|*}"
  text="${TEXTS[$i]}"
  case "${KINDS[$i]}" in
    can)
      if ((PICKED[i])); then
        mark="${GREEN}[x]${RESET}"
        color="$GREEN"
        [[ "$MODE" == unlink || "$text" == *replace* ]] && color="$YELLOW"
      else
        mark='[ ]'
        text="${TEXTS_OFF[$i]}"
      fi
      ;;
    done) mark=" ${GREEN}✓${RESET} " ;;
    problem) mark=" ${YELLOW}!${RESET} "; color="$YELLOW" ;;
    none) mark=" ${DIM}-${RESET} " ;;
  esac
  ((i == CURSOR)) && pointer="${CYAN}>${RESET}"
  printf -v name '%-9s' "$name"
  ((i == CURSOR)) && name="${BOLD}${name}${RESET}"
  ROW="  $pointer $mark $name  ${color}${text}${RESET}"
}

draw() {
  local eol=$'\033[K\n' out=$'\033[H' size rows cols i first=0 last action other head hint
  local entry name from to detail full=true n=${#ENTRIES[@]}

  size="$(stty size 2>/dev/null || true)"
  rows="${size% *}"
  cols="${size#* }"
  [[ "$rows" =~ ^[1-9][0-9]*$ ]] || rows=24
  [[ "$cols" =~ ^[1-9][0-9]*$ ]] || cols=80

  count_rows
  if [[ "$MODE" == install ]]; then
    head="${BOLD}${GREEN}[ INSTALL ]${RESET}  ${DIM}unlink${RESET}"
    hint='Choose what to link into your home folder.'
    action="link $SELECTED config"
    other=unlink
  else
    head="${DIM}install${RESET}  ${BOLD}${YELLOW}[ UNLINK ]${RESET}"
    hint="Choose which links to remove. Your configs stay in $(short_path "$DOTVERSE")."
    action="remove $SELECTED link"
    other=install
  fi
  ((SELECTED == 1)) || action="${action}s"
  ((SELECTED)) || action='nothing selected'
  ((SELECTABLE)) || action='nothing to do'

  # Small windows drop the extras, and tiny ones also scroll the list.
  last=$((n - 1))
  if ((rows < n + 12)); then
    full=false
    if ((rows < n + 3)); then
      last=$((rows - 4))
      ((last < 0)) && last=0
      ((CURSOR > last)) && first=$((CURSOR - last))
      last=$((first + last))
    fi
  fi

  [[ "$full" == true ]] && out+="$eol"
  out+="  ${BOLD}dotverse${RESET}    $head$eol"
  [[ "$full" == true ]] && out+="$eol  $hint$eol$eol"
  for ((i = first; i <= last; i++)); do
    draw_row "$i"
    out+="$ROW$eol"
  done
  if [[ "$full" == true ]]; then
    entry="${ENTRIES[$CURSOR]}"
    name="${entry%%/*}"
    name="${name%%|*}"
    from="${SHORT_TARGETS[$CURSOR]}"
    to="${SHORT_SOURCES[$CURSOR]}"
    detail="  $name:  $from  →  $to"
    if ((${#detail} > cols)); then
      detail="  $name:  ${from}${RESET}${eol}  ${DIM}→  $to"
    fi
    out+="$eol  ${DIM}${detail#  }${RESET}$eol$eol"
  fi
  out+="  ${BOLD}Enter${RESET}  $action$eol"
  out+="  ${DIM}↑ ↓ move    Space select    A all    M switch to $other    Q quit${RESET}"
  printf '%s\033[K\033[J' "$out"
}

# Sets KEY to a name or a character. Fails when input ends.
read_key() {
  local char

  # -d '' keeps Enter ($'\n') distinct from keys that send no usable character.
  IFS= read -rsn1 -d '' KEY || return 1
  case "$KEY" in
    $'\n'|$'\r') KEY=enter ;;
    ' ') KEY=space ;;
    $'\xe0')
      # bash 3.2 reads single bytes; Thai characters are three.
      IFS= read -rsn1 -d '' -t 1 char 2>/dev/null && KEY+="$char"
      IFS= read -rsn1 -d '' -t 1 char 2>/dev/null && KEY+="$char"
      ;;
    $'\033')
      KEY=esc
      IFS= read -rsn1 -d '' -t "$ESC_TIMEOUT" char 2>/dev/null || return 0
      [[ "$char" == '[' || "$char" == O ]] || return 0
      # Read the whole sequence so its tail is never taken for another key.
      KEY=unknown
      while IFS= read -rsn1 -d '' -t 1 char 2>/dev/null; do
        case "$char" in
          [0-9\;]) ;;
          A) KEY=up; break ;;
          B) KEY=down; break ;;
          *) break ;;
        esac
      done
      ;;
  esac

  # The same keys with a Thai keyboard layout active.
  case "$KEY" in
    'ฟ') KEY=a ;;
    'ท') KEY=m ;;
    'ๆ') KEY=q ;;
    'า') KEY=k ;;
    $'\xe0\xb9\x88') KEY=j ;; # mai ek, a combining mark
  esac
}

toggle_all() {
  local i value=1

  count_rows
  ((SELECTED == SELECTABLE)) && value=0
  for i in "${!KINDS[@]}"; do
    if [[ "${KINDS[$i]}" == can ]]; then PICKED[i]=$value; fi
  done
}

pick() {
  local i entry last=$((${#ENTRIES[@]} - 1)) confirmed=false

  SHORT_TARGETS=()
  SHORT_SOURCES=()
  for i in "${!ENTRIES[@]}"; do
    entry="${ENTRIES[$i]}"
    SHORT_TARGETS[i]="$(short_path "${entry#*|}")"
    SHORT_SOURCES[i]="$(short_path "$DOTVERSE/${entry%%|*}")"
  done
  open_screen

  while draw; read_key; do
    case "$KEY" in
      up|k|K)   if ((CURSOR > 0)); then CURSOR=$((CURSOR - 1)); fi ;;
      down|j|J) if ((CURSOR < last)); then CURSOR=$((CURSOR + 1)); fi ;;
      space)    if [[ "${KINDS[$CURSOR]}" == can ]]; then PICKED[CURSOR]=$((1 - PICKED[CURSOR])); fi ;;
      a|A)      toggle_all ;;
      m|M)
        if [[ "$MODE" == unlink ]]; then MODE=install; else MODE=unlink; fi
        load_rows
        ;;
      enter)   confirmed=true; break ;;
      q|Q|esc) break ;;
    esac
  done
  close_screen
  [[ "$confirmed" == true ]]
}

# ── Zsh plugins ───────────────────────────────────────────────────────────────

# Where oh-my-zsh lives, from the `export ZSH=...` line in our own .zshrc.
zsh_dir() {
  local dir=''

  if [[ -f "$DOTVERSE/zsh/.zshrc" ]]; then
    dir="$(sed -n "s/^export[[:space:]]\{1,\}ZSH=//p" "$DOTVERSE/zsh/.zshrc" | tr -d "\"'")"
    dir="${dir%%$'\n'*}"
    dir="${dir/#\~/$HOME}"
    dir="${dir//\$\{HOME\}/$HOME}"
    dir="${dir//\$HOME/$HOME}"
  fi
  [[ "$dir" == /* ]] || dir="$HOME/.oh-my-zsh"
  printf '%s' "$dir"
}

# Counts as installed only if the marker file exists, so an interrupted clone is
# noticed. Clones under a temporary name first to never leave one behind.
ensure_clone() {
  local name="$1" url="$2" dir="$3" marker="$4" error=''

  if [[ -e "$dir/$marker" ]]; then
    printf '    %s✓%s %s already installed\n' "$GREEN" "$RESET" "$name"
    return 0
  fi

  if [[ -L "$dir" || (-e "$dir" && ! -d "$dir") ]] || [[ -d "$dir" && -n "$(ls -A "$dir")" ]]; then
    error="$(short_path "$dir") exists but is incomplete. Move or delete it, then run ./install.sh again."
  elif ! command -v git >/dev/null 2>&1; then
    error='git is not installed'
  else
    printf '      downloading %s...\n' "$name"
    CLONE_TMP="$dir.partial.$$"
    if mkdir -p "$(dirname "$dir")" &&
      GIT_TERMINAL_PROMPT=0 git clone --quiet "$url" "$CLONE_TMP" </dev/null &&
      { [[ ! -d "$dir" ]] || rmdir "$dir"; } && mv "$CLONE_TMP" "$dir"; then
      CLONE_TMP=''
      printf '    %s✓%s %s installed\n' "$GREEN" "$RESET" "$name"
      return 0
    fi
    rm -rf "$CLONE_TMP"
    CLONE_TMP=''
    error='download failed. Your links are fine; run ./install.sh again to retry.'
  fi
  printf '    %s!%s %s: %s\n' "$YELLOW" "$RESET" "$name" "$error"
  FAILED=$((FAILED + 1))
  return 1
}

install_zsh_plugins() {
  local dir

  dir="$(zsh_dir)"
  printf '\n  %sZsh plugins%s\n' "$BOLD" "$RESET"
  ensure_clone oh-my-zsh 'https://github.com/ohmyzsh/ohmyzsh.git' "$dir" oh-my-zsh.sh || return 0
  ensure_clone zsh-autosuggestions 'https://github.com/zsh-users/zsh-autosuggestions.git' \
    "$dir/custom/plugins/zsh-autosuggestions" zsh-autosuggestions.zsh || return 0
}

# ── Main ──────────────────────────────────────────────────────────────────────

main() {
  local arg entry yes=false found=false

  MODE=install
  for arg in "$@"; do
    case "$arg" in
      -y|--yes) yes=true ;;
      --unlink|--uninstall) MODE=unlink ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; die "unknown option: $arg" 2 ;;
    esac
  done

  DOTVERSE="${DOTVERSE:-$(script_dir)}"
  [[ -d "$DOTVERSE" ]] || die "repo folder not found: $DOTVERSE"
  DOTVERSE="$(cd "$DOTVERSE" && pwd)"

  ENTRIES=("${SYMLINKS[@]}")
  case "$(uname -s)" in
    Darwin) ENTRIES+=("${MACOS_SYMLINKS[@]}") ;;
    Linux) ENTRIES+=("${LINUX_SYMLINKS[@]}") ;;
  esac

  for entry in "${ENTRIES[@]}"; do
    if [[ -e "$DOTVERSE/${entry%%|*}" ]]; then found=true; fi
  done
  [[ "$found" == true ]] || die "no configs found in $DOTVERSE"

  trap cleanup EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 131' QUIT
  trap 'exit 143' TERM

  load_rows
  if [[ "$yes" != true ]]; then
    if [[ ! -t 0 || ! -t 1 || "${TERM:-dumb}" == dumb ]]; then
      die 'no interactive terminal; add --yes to apply to every config' 2
    fi
    if ! pick; then
      printf '\n  Cancelled, nothing changed.\n\n'
      exit 0
    fi
    count_rows
    if ((SELECTABLE && !SELECTED)); then
      printf '\n  Nothing selected, nothing changed.\n\n'
      exit 0
    fi
  fi

  apply
  if [[ "$MODE" == install ]]; then
    case "$(link_state "$DOTVERSE/zsh/.zshrc" "$HOME/.zshrc")" in
      linked|inside) install_zsh_plugins ;;
    esac
  fi
  printf '\n'
  ((FAILED == 0)) || exit 1
}

# One line, so bash has read the whole file before anything runs.
main "$@"; exit
