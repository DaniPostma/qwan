# fish completion for qwan
# Installed as /usr/share/fish/vendor_completions.d/qwan.fish (or equivalent).

complete -c qwan -f

# Global options
complete -c qwan -n '__fish_use_subcommand' -s h -l help -d 'Show help'
complete -c qwan -n '__fish_use_subcommand' -s V -l version -d 'Show version'
complete -c qwan -n '__fish_use_subcommand' -l no-color -d 'Disable colored output'
complete -c qwan -n '__fish_use_subcommand' -l json -d 'Emit machine-readable JSON where supported'

# Top-level commands
complete -c qwan -n '__fish_use_subcommand' -a init -d 'Initialize a QWAN project'
complete -c qwan -n '__fish_use_subcommand' -a compile -d 'Compile a model spec into a qbin v2 bank'
complete -c qwan -n '__fish_use_subcommand' -a train -d 'Train or fine-tune a local model'
complete -c qwan -n '__fish_use_subcommand' -a chat -d 'Start an interactive chat session'
complete -c qwan -n '__fish_use_subcommand' -a inspect -d 'Inspect tensors or model metadata'
complete -c qwan -n '__fish_use_subcommand' -a doctor -d 'Check the local QWAN environment'
complete -c qwan -n '__fish_use_subcommand' -a install -d 'Install a model or artifact into the local store'
complete -c qwan -n '__fish_use_subcommand' -a update -d 'Update QWAN-managed artifacts'
complete -c qwan -n '__fish_use_subcommand' -a serve -d 'Serve a local model endpoint'
complete -c qwan -n '__fish_use_subcommand' -a bench -d 'Benchmark a model or operation'
complete -c qwan -n '__fish_use_subcommand' -a config -d 'Read or modify QWAN configuration'
complete -c qwan -n '__fish_use_subcommand' -a models -d 'List and manage local models'
complete -c qwan -n '__fish_use_subcommand' -a pack -d 'Package a model or project artifact'
complete -c qwan -n '__fish_use_subcommand' -a studio -d 'Open the terminal studio workbench'
complete -c qwan -n '__fish_use_subcommand' -a uninstall -d 'Remove QWAN-managed artifacts'

# inspect subcommands
complete -c qwan -n '__fish_seen_subcommand_from inspect; and not __fish_seen_subcommand_from tensors model' -a tensors -d 'Inspect tensor data'
complete -c qwan -n '__fish_seen_subcommand_from inspect; and not __fish_seen_subcommand_from tensors model' -a model -d 'Inspect model structure and metadata'

# train options
complete -c qwan -n '__fish_seen_subcommand_from train' -l tui -d 'Use the interactive training TUI'
complete -c qwan -n '__fish_seen_subcommand_from train' -l resume -d 'Resume from a checkpoint'
complete -c qwan -n '__fish_seen_subcommand_from train' -l epochs -r -d 'Number of epochs'
complete -c qwan -n '__fish_seen_subcommand_from train' -l steps -r -d 'Number of steps'
complete -c qwan -n '__fish_seen_subcommand_from train' -l seed -r -d 'Random seed'

# compile options
complete -c qwan -n '__fish_seen_subcommand_from compile' -l spec -r -F -d 'Model spec path'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l out -r -d 'Output qbin path'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l validate -d 'Validate without writing output'

# chat options
complete -c qwan -n '__fish_seen_subcommand_from chat' -l model -r -d 'Model path or name'
complete -c qwan -n '__fish_seen_subcommand_from chat' -l system -r -d 'System prompt'

# serve options
complete -c qwan -n '__fish_seen_subcommand_from serve' -l host -r -d 'Bind address'
complete -c qwan -n '__fish_seen_subcommand_from serve' -l port -r -d 'Bind port'
complete -c qwan -n '__fish_seen_subcommand_from serve' -l model -r -d 'Model path or name'

# bench options
complete -c qwan -n '__fish_seen_subcommand_from bench' -l model -r -d 'Model path or name'
complete -c qwan -n '__fish_seen_subcommand_from bench' -l iterations -r -d 'Iteration count'

# config subcommands
complete -c qwan -n '__fish_seen_subcommand_from config; and not __fish_seen_subcommand_from get set list unset edit' -a get -d 'Read a configuration value'
complete -c qwan -n '__fish_seen_subcommand_from config; and not __fish_seen_subcommand_from get set list unset edit' -a set -d 'Set a configuration value'
complete -c qwan -n '__fish_seen_subcommand_from config; and not __fish_seen_subcommand_from get set list unset edit' -a list -d 'List configuration values'
complete -c qwan -n '__fish_seen_subcommand_from config; and not __fish_seen_subcommand_from get set list unset edit' -a unset -d 'Remove a configuration value'
complete -c qwan -n '__fish_seen_subcommand_from config; and not __fish_seen_subcommand_from get set list unset edit' -a edit -d 'Edit the configuration file'

# models subcommands
complete -c qwan -n '__fish_seen_subcommand_from models; and not __fish_seen_subcommand_from list info verify remove' -a list -d 'List installed models'
complete -c qwan -n '__fish_seen_subcommand_from models; and not __fish_seen_subcommand_from list info verify remove' -a info -d 'Show model details'
complete -c qwan -n '__fish_seen_subcommand_from models; and not __fish_seen_subcommand_from list info verify remove' -a verify -d 'Verify a model artifact'
complete -c qwan -n '__fish_seen_subcommand_from models; and not __fish_seen_subcommand_from list info verify remove' -a remove -d 'Remove an installed model'

# Common command options
complete -c qwan -n '__fish_seen_subcommand_from init compile train chat inspect doctor install update serve bench config models pack studio uninstall' -s h -l help -d 'Show command help'
complete -c qwan -n '__fish_seen_subcommand_from init compile train chat inspect doctor install update serve bench config models pack studio uninstall' -l no-color -d 'Disable colored output'
