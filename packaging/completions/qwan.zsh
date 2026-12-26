#compdef qwan
# zsh completion for qwan
# Installed as _qwan in a directory on $fpath.

_qwan() {
    local -a commands
    commands=(
        'init:Initialize a QWAN project'
        'compile:Compile a model spec into a qbin v2 bank'
        'train:Train or fine-tune a local model'
        'chat:Start an interactive chat session'
        'inspect:Inspect tensors or model metadata'
        'doctor:Check the local QWAN environment'
        'install:Install a model or artifact into the local store'
        'update:Update QWAN-managed artifacts'
        'serve:Serve a local model endpoint'
        'bench:Benchmark a model or operation'
        'config:Read or modify QWAN configuration'
        'models:List and manage local models'
        'pack:Package a model or project artifact'
        'studio:Open the terminal studio workbench'
        'uninstall:Remove QWAN-managed artifacts'
    )

    _arguments -C \
        '(-h --help)'{-h,--help}'[Show help]' \
        '(-V --version)'{-V,--version}'[Show version]' \
        '--no-color[Disable colored output]' \
        '--json[Emit machine-readable JSON where supported]' \
        '1:command:->command' \
        '*::arg:->args'

    case $state in
        command)
            _describe -t commands 'qwan command' commands
            ;;
        args)
            case $words[1] in
                inspect)
                    if (( CURRENT == 2 )); then
                        local -a inspect_cmds
                        inspect_cmds=(
                            'tensors:Inspect tensor data'
                            'model:Inspect model structure and metadata'
                        )
                        _describe -t commands 'inspect subcommand' inspect_cmds
                    else
                        _arguments '--help[Show help]' '--json[Emit JSON]' '--no-color[Disable color]'
                    fi
                    ;;
                train)
                    _arguments \
                        '--tui[Use the interactive training TUI]' \
                        '--resume[Resume from a checkpoint]' \
                        '--epochs[Number of epochs]:epochs:' \
                        '--steps[Number of steps]:steps:' \
                        '--seed[Random seed]:seed:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                compile)
                    _arguments \
                        '--spec[Model spec path]:file:_files -g "*.qms"' \
                        '--out[Output qbin path]:file:_files -g "*.qbin"' \
                        '--validate[Validate without writing output]' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                chat)
                    _arguments \
                        '--model[Model path or name]:model:' \
                        '--system[System prompt]:prompt:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                serve)
                    _arguments \
                        '--host[Bind address]:host:' \
                        '--port[Bind port]:port:' \
                        '--model[Model path or name]:model:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                bench)
                    _arguments \
                        '--model[Model path or name]:model:' \
                        '--iterations[Iteration count]:count:' \
                        '--json[Emit JSON]' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                config)
                    local -a config_cmds
                    config_cmds=(
                        'get:Read a configuration value'
                        'set:Set a configuration value'
                        'list:List configuration values'
                        'unset:Remove a configuration value'
                        'edit:Edit the configuration file'
                    )
                    _describe -t commands 'config subcommand' config_cmds
                    ;;
                models)
                    local -a model_cmds
                    model_cmds=(
                        'list:List installed models'
                        'info:Show model details'
                        'verify:Verify a model artifact'
                        'remove:Remove an installed model'
                    )
                    _describe -t commands 'models subcommand' model_cmds
                    ;;
                *)
                    _arguments '--help[Show help]' '--no-color[Disable color]' '--json[Emit JSON]'
                    ;;
            esac
            ;;
    esac
}

_qwan "$@"
