#compdef qwan-studio
# zsh completion for qwan-studio
# Installed as _qwan-studio in a directory on $fpath.

_qwan-studio() {
    local -a subviews tabs themes
    subviews=(
        'settings:Browse and edit the 1,110 schema-defined settings'
        'explorer:Inspect model and graph internals'
        'train:Open the live training and adaptation view'
        'graph:Open the graph view'
    )
    tabs=(home models graph train inspect compiler settings)
    themes=(dark light)

    _arguments -C \
        '(-h --help)'{-h,--help}'[Show help]' \
        '--version[Show version]' \
        '(-w --workspace)'{-w,--workspace}'[Workspace directory to open]:directory:_directories' \
        '(-m --model)'{-m,--model}'[Model artifact to select on launch]:file:_files -g "*.qbin *.qms"' \
        '(-t --tab)'{-t,--tab}'[Tab to open on launch]:tab:('${^tabs}')' \
        '--theme[Theme to use on launch]:theme:('${^themes}')' \
        '--no-splash[Skip the boot splash screen]' \
        '--tui[Force the interactive Textual UI]' \
        '(--tui)--no-tui[Print the session overview without launching the TUI]' \
        '(--tui)--overview[Print the session overview without launching the TUI]' \
        '--plain[Force plain text output for the overview]' \
        '--json[Print the session overview as JSON]' \
        '1:subview:->subview' \
        '*::arg:->args'

    case $state in
        subview)
            _describe -t subviews 'qwan-studio subview' subviews
            ;;
        args)
            _arguments \
                '(-h --help)'{-h,--help}'[Show command help]' \
                '--plain[Force plain text output]' \
                '--json[Emit machine-readable JSON where supported]'
            ;;
    esac
}

_qwan-studio "$@"
