# Prebuilt-artifact Nix package for QWAN.
#
# Build and install phases only unpack and copy the release bundle; no
# compiler or build toolchain is invoked. The hash values below are
# release-gate pins that must match packaging/checksums/SHA256SUMS before
# publishing a release (SRI form of the SHA-256 digests).
{ lib
, stdenv
, fetchurl
, autoPatchelfHook ? null
}:

let
  version = "2.0.0";

  artifacts = {
    x86_64-linux = {
      url = "https://github.com/DaniPostma/qwan/releases/download/v${version}/qwan-${version}-linux-x86_64.tar.gz";
      hash = "sha256-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
    };
    aarch64-linux = {
      url = "https://github.com/DaniPostma/qwan/releases/download/v${version}/qwan-${version}-linux-aarch64.tar.gz";
      hash = "sha256-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
    };
    x86_64-darwin = {
      url = "https://github.com/DaniPostma/qwan/releases/download/v${version}/qwan-${version}-darwin-x86_64.tar.gz";
      hash = "sha256-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
    };
    aarch64-darwin = {
      url = "https://github.com/DaniPostma/qwan/releases/download/v${version}/qwan-${version}-darwin-aarch64.tar.gz";
      hash = "sha256-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
    };
  };

  system = stdenv.hostPlatform.system;

  artifact = artifacts.${system} or (throw
    "qwan ${version} has no prebuilt artifact for system ${system}");
in
stdenv.mkDerivation {
  pname = "qwan";
  inherit version;

  src = fetchurl {
    inherit (artifact) url hash;
  };

  nativeBuildInputs = lib.optionals (stdenv.isLinux && autoPatchelfHook != null) [
    autoPatchelfHook
  ];

  buildInputs = lib.optionals stdenv.isLinux [
    stdenv.cc.cc.lib
  ];

  sourceRoot = ".";
  dontConfigure = true;
  dontBuild = true;
  dontStrip = true;

  installPhase = ''
    runHook preInstall

    install -d "$out/bin" "$out/lib" "$out/share"
    cp -a bin/. "$out/bin/"
    chmod 0755 "$out/bin/qwan" "$out/bin/qwan-studio"
    for helper in qwan-compile qwan-run; do
      if [ -f "$out/bin/$helper" ]; then
        chmod 0755 "$out/bin/$helper"
      fi
    done

    if [ -d lib/qwan ]; then
      cp -a lib/qwan "$out/lib/"
    fi

    cp -a share/. "$out/share/"

    runHook postInstall
  '';

  meta = with lib; {
    description = "Local-first neural retrieval engine with the qwan CLI and qwan-studio workbench";
    homepage = "https://github.com/DaniPostma/qwan";
    license = licenses.mit;
    mainProgram = "qwan-studio";
    platforms = platforms.unix;
  };
}
