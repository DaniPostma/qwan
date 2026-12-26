class Qwan < Formula
  desc "Local-first neural retrieval engine, CLI, and Studio workbench"
  homepage "https://github.com/DaniPostma/qwan"
  version "2.0.0"
  license "MIT"

  # Prebuilt platform artifacts published by the release workflow. The URLs are
  # the release targets; the checksum digits are release-gate pins that must be
  # replaced from packaging/checksums/SHA256SUMS (or the rendered release
  # manifest) before submitting this formula or opening a tap PR.
  on_macos do
    if Hardware::CPU.arm?
      url "https://github.com/DaniPostma/qwan/releases/download/v2.0.0/qwan-2.0.0-darwin-aarch64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000000"
    else
      url "https://github.com/DaniPostma/qwan/releases/download/v2.0.0/qwan-2.0.0-darwin-x86_64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000000"
    end
  end

  on_linux do
    if Hardware::CPU.arm?
      url "https://github.com/DaniPostma/qwan/releases/download/v2.0.0/qwan-2.0.0-linux-aarch64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000000"
    else
      url "https://github.com/DaniPostma/qwan/releases/download/v2.0.0/qwan-2.0.0-linux-x86_64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000000"
    end
  end

  depends_on "python@3.12"

  def install
    bin.install "bin/qwan", "bin/qwan-studio"

    %w[qwan-compile qwan-run].each do |helper|
      bin.install "bin/#{helper}" if (buildpath/"bin"/helper).executable?
    end

    if (buildpath/"lib/qwan").directory?
      (lib/"qwan").mkpath
      (lib/"qwan").install (buildpath/"lib/qwan").children
    end

    man1.install "share/man/man1/qwan.1", "share/man/man1/qwan-studio.1"

    bash_completion.install(
      "share/bash-completion/completions/qwan" => "qwan",
      "share/bash-completion/completions/qwan-studio" => "qwan-studio",
    )
    zsh_completion.install(
      "share/zsh/site-functions/_qwan" => "_qwan",
      "share/zsh/site-functions/_qwan-studio" => "_qwan-studio",
    )
    fish_completion.install(
      "share/fish/vendor_completions.d/qwan.fish" => "qwan.fish",
      "share/fish/vendor_completions.d/qwan-studio.fish" => "qwan-studio.fish",
    )

    if (buildpath/"share/applications/qwan-studio.desktop").exist?
      (share/"applications").mkpath
      (share/"applications").install "share/applications/qwan-studio.desktop"
    end
    if (buildpath/"share/icons/hicolor/scalable/apps/qwan-studio.svg").exist?
      (share/"icons/hicolor/scalable/apps").mkpath
      (share/"icons/hicolor/scalable/apps").install "share/icons/hicolor/scalable/apps/qwan-studio.svg"
    end
    if (buildpath/"share/metainfo/io.qwan.Studio.metainfo.xml").exist?
      (share/"metainfo").mkpath
      (share/"metainfo").install "share/metainfo/io.qwan.Studio.metainfo.xml"
    end
    if (buildpath/"share/doc/qwan").directory?
      (share/"doc/qwan").mkpath
      (share/"doc/qwan").install (buildpath/"share/doc/qwan").children
    end
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/qwan --version")
    assert_predicate bin/"qwan-studio", :executable?
    assert_match(/studio/i, shell_output("#{bin}/qwan-studio --help"))
  end
end
