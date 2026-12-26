# fish completion for qwan-studio
# Installed as /usr/share/fish/vendor_completions.d/qwan-studio.fish (or equivalent).

complete -c qwan-studio -f

# Subviews
complete -c qwan-studio -n '__fish_use_subcommand' -a settings -d 'Browse and edit settings'
complete -c qwan-studio -n '__fish_use_subcommand' -a explorer -d 'Inspect model and graph internals'
complete -c qwan-studio -n '__fish_use_subcommand' -a train -d 'Open the live training view'
complete -c qwan-studio -n '__fish_use_subcommand' -a graph -d 'Open the graph view'

# Options
complete -c qwan-studio -s h -l help -d 'Show help'
complete -c qwan-studio -l version -d 'Show version'
complete -c qwan-studio -s w -l workspace -r -a '(__fish_complete_directories)' -d 'Workspace directory to open'
complete -c qwan-studio -s m -l model -r -F -d 'Model artifact to select on launch'
complete -c qwan-studio -s t -l tab -r -a 'home models graph train inspect compiler settings' -d 'Tab to open on launch'
complete -c qwan-studio -l theme -r -a 'dark light' -d 'Theme to use on launch'
complete -c qwan-studio -l no-splash -d 'Skip the boot splash screen'
complete -c qwan-studio -l tui -d 'Force the interactive Textual UI'
complete -c qwan-studio -l no-tui -d 'Print the session overview without the TUI'
complete -c qwan-studio -l overview -d 'Print the session overview without the TUI'
complete -c qwan-studio -l plain -d 'Force plain text output for the overview'
complete -c qwan-studio -l json -d 'Print the session overview as JSON'
