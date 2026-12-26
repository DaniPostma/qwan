{ lib
, python3
, installShellFiles
, src
}:

python3.pkgs.buildPythonApplication rec {
  pname = "qwan";
  version = "2.0.0";
  pyproject = true;

  inherit src;

  nativeBuildInputs = [
    python3.pkgs.hatchling
    python3.pkgs.setuptools
    python3.pkgs.wheel
    installShellFiles
  ];

  dependencies = with python3.pkgs; [
    rich
    textual
  ];

  pythonImportsCheck = [ "qwan_cli" ];

  postInstall = ''
    installManPage ${src}/packaging/man/qwan.1
    installShellCompletion \
      --cmd qwan \
      --bash ${src}/packaging/completions/qwan.bash \
      --zsh ${src}/packaging/completions/qwan.zsh \
      --fish ${src}/packaging/completions/qwan.fish
  '';

  meta = with lib; {
    description = "Self-contained neural retrieval and inference CLI with a Textual terminal UI";
    homepage = "https://github.com/DaniPostma/qwan";
    license = licenses.mit;
    mainProgram = "qwan";
    platforms = platforms.unix;
  };
}
