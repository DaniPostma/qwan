# bash completion for qwan-studio
# Installed as /usr/share/bash-completion/completions/qwan-studio (or equivalent).

_qwan_studio_complete() {
    local cur prev words cword
    if declare -F _init_completion >/dev/null 2>&1; then
        _init_completion || return
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        prev="${COMP_WORDS[COMP_CWORD-1]}"
        words=("${COMP_WORDS[@]}")
        cword="${COMP_CWORD}"
    fi

    local -a subviews=("settings" "explorer" "train" "graph")
    local -a tabs=("home" "models" "graph" "train" "inspect" "compiler" "settings")
    local -a themes=("dark" "light")
    local -a opts=(
        "-h" "--help" "--version"
        "-w" "--workspace"
        "-m" "--model"
        "-t" "--tab"
        "--theme" "--no-splash" "--tui"
        "--no-tui" "--overview"
        "--plain" "--json"
    )

    case "${prev}" in
        -w|--workspace|-m|--model)
            COMPREPLY=( $(compgen -f -- "${cur}") )
            return 0
            ;;
        -t|--tab)
            COMPREPLY=( $(compgen -W "${tabs[*]}" -- "${cur}") )
            return 0
            ;;
        --theme)
            COMPREPLY=( $(compgen -W "${themes[*]}" -- "${cur}") )
            return 0
            ;;
    esac

    if [[ ${cword} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${subviews[*]} ${opts[*]}" -- "${cur}") )
        return 0
    fi

    COMPREPLY=( $(compgen -W "${opts[*]}" -- "${cur}") )
}

complete -F _qwan_studio_complete qwan-studio
