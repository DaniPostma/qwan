# bash completion for qwan
# Installed as /usr/share/bash-completion/completions/qwan (or equivalent).

_qwan_complete() {
    local cur prev words cword
    if declare -F _init_completion >/dev/null 2>&1; then
        _init_completion || return
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        prev="${COMP_WORDS[COMP_CWORD-1]}"
        words=("${COMP_WORDS[@]}")
        cword="${COMP_CWORD}"
    fi

    local global_opts="--help -h --version -V --no-color --json"
    local commands="init compile train chat inspect doctor install update serve bench config models pack studio uninstall"

    if [[ ${cword} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands} ${global_opts}" -- "${cur}") )
        return 0
    fi

    case "${words[1]}" in
        inspect)
            if [[ ${cword} -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "tensors model --help" -- "${cur}") )
            else
                COMPREPLY=( $(compgen -W "--help --json --no-color" -- "${cur}") )
            fi
            ;;
        train)
            COMPREPLY=( $(compgen -W "--tui --resume --epochs --steps --seed --help --no-color" -- "${cur}") )
            ;;
        compile)
            COMPREPLY=( $(compgen -W "--spec --out --validate --help --no-color" -- "${cur}") )
            ;;
        chat)
            COMPREPLY=( $(compgen -W "--model --system --help --no-color" -- "${cur}") )
            ;;
        serve)
            COMPREPLY=( $(compgen -W "--host --port --model --help --no-color" -- "${cur}") )
            ;;
        bench)
            COMPREPLY=( $(compgen -W "--model --iterations --json --help --no-color" -- "${cur}") )
            ;;
        config)
            COMPREPLY=( $(compgen -W "get set list unset edit --help" -- "${cur}") )
            ;;
        models)
            COMPREPLY=( $(compgen -W "list info verify remove --help --json" -- "${cur}") )
            ;;
        *)
            COMPREPLY=( $(compgen -W "${global_opts}" -- "${cur}") )
            ;;
    esac
}

complete -F _qwan_complete qwan
