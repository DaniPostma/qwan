{
  description = "QWAN - local-first neural retrieval engine, qwan CLI, and qwan-studio workbench";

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

      mkQwan = pkgs: pkgs.callPackage ./package.nix { };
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
            program = "${qwan}/bin/qwan-studio";
          };
          qwan = {
            type = "app";
            program = "${qwan}/bin/qwan";
          };
          qwan-studio = {
            type = "app";
            program = "${qwan}/bin/qwan-studio";
          };
        });

      devShells = forAllSystems (pkgs:
        let
          qwan = mkQwan pkgs;
        in
        {
          default = pkgs.mkShell {
            packages = [ qwan pkgs.python3 ];
          };
        });
    };
}
