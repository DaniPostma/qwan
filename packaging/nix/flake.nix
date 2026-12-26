{
  description = "QWAN - self-contained neural retrieval and inference CLI";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];

      forAllSystems = f:
        nixpkgs.lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));

      # The flake is intended to be evaluated with the repository root as its
      # source (copy this file to the repository root before running Nix).
      # Keeping package.nix under packaging/nix avoids duplicating the
      # derivation at the root.
      packageFile =
        if builtins.pathExists (self + "/packaging/nix/package.nix")
        then self + "/packaging/nix/package.nix"
        else self + "/package.nix";

      mkQwan = pkgs: pkgs.callPackage packageFile { src = self; };
    in
    {
      packages = forAllSystems (pkgs:
        let
          qwan = mkQwan pkgs;
        in
        {
          inherit qwan;
          default = qwan;
        });

      apps = forAllSystems (pkgs:
        let
          qwan = mkQwan pkgs;
        in
        {
          default = {
            type = "app";
            program = "${qwan}/bin/qwan";
          };
          qwan = {
            type = "app";
            program = "${qwan}/bin/qwan";
          };
        });

      devShells = forAllSystems (pkgs:
        let
          qwan = mkQwan pkgs;
        in
        {
          default = pkgs.mkShell {
            inputsFrom = [ qwan ];
            packages = [ pkgs.python3 ];
          };
        });
    };
}
