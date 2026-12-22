<div align="center">

<picture>
  <source srcset="https://fonts.gstatic.com/s/e/notoemoji/latest/1f41f/512.webp" type="image/webp">
  <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f41f/512.gif" alt="🐟" width="100" height="100">
</picture>

# TunaOS

**Cloud-native Enterprise Linux desktops, the tools that build them, and the applications that ship on them.** [tunaos.org](https://tunaos.org) · [Documentation](https://tunaos.org/docs/intro) · [Download](https://tunaos.org/download) · [Build matrix](https://tunaos.org/matrix)

</div>

---

TunaOS builds desktop operating systems as [bootc](https://containers.github.io/bootc/) OCI images: pull one, boot it, or rebase onto it, with atomic updates and a rollback to the previous image. The images run GNOME, KDE Plasma, COSMIC, Niri, XFCE or Pantheon on AlmaLinux, CentOS Stream, Fedora and several community bases. Around the images sits the rest of the work: a build and boot-test pipeline, a Flatpak remote of GTK4 applications that install on any distribution, package repositories for what Enterprise Linux does not carry yet, and Escape Hatch, which moves a Windows, macOS or Linux PC to TunaOS. Inspired by [Bluefin](https://projectbluefin.io) and the [Universal Blue](https://universal-blue.org/) community.

## Start here

| If you | Start with |
|---|---|
| Want to help without code | [**Donate time with your AI CLI**](https://hub.tunaos.org/#contribute) — use the hub's existing round-robin setup |
| Run Windows and want to try Linux | [**Escape Hatch**](https://tunaos.org/docs/media-writer) — moves a Windows, macOS or Linux PC to TunaOS, or writes a USB installer |
| Want an ISO to install | [**Download**](https://tunaos.org/download) — live ISOs for every published image |
| Already run bootc | `sudo bootc switch ghcr.io/tuna-os/albacore:gnome` |
| Want the applications, on any distribution | [**Flatpaks**](https://tunaos.org/flatpak) — the office suite, terminals, a file manager, a Homebrew front end |
| Want to build your own media | [**ISO builder**](https://tunaos.org/iso-builder) — builds a live ISO in the browser |

## The images

Four images cover most people. Each is one base distribution with a choice of desktop.

| Image | Base | For |
|---|---|---|
| [**Albacore**](https://tunaos.org/albacore) | AlmaLinux 10 | A 10-year support cycle. The daily driver |
| [**Yellowfin**](https://tunaos.org/yellowfin) | AlmaLinux Kitten 10 | Newer packages on a near-enterprise base |
| [**Skipjack**](https://tunaos.org/skipjack) | CentOS Stream 10 | A preview of where Enterprise Linux is going |
| [**Bonito**](https://tunaos.org/bonito) | Fedora 44 | The latest packages and kernel |

Other bases — Ubuntu, Arch, Debian, openSUSE, Gentoo, RHEL and the rolling-release siblings — are published too: see [all variants](https://tunaos.org/variants) and the [build matrix](https://tunaos.org/matrix), which shows what is built and what has a live ISO. Tags combine a desktop with an optional hardware suffix:

```
ghcr.io/tuna-os/yellowfin:gnome
ghcr.io/tuna-os/albacore:kde-nvidia
ghcr.io/tuna-os/skipjack:gnome-hwe
```

## Applications

Built in this org. Most are Flatpaks, published on [FlatPark](https://flatpark.org) or on their way there. The [Flatpak page](https://tunaos.org/flatpak) lists what you can install today.

| Project | What it is |
|---|---|
| [gtk-office-suite](https://github.com/tuna-os/gtk-office-suite) | Letters, Tables and Decks: a word processor, spreadsheet and presentation app in Rust and GTK 4. DOCX, ODT, XLSX, ODS and PPTX in, PDF out. |
| [blueshell](https://github.com/tuna-os/blueshell) | A container-native terminal for GNOME on the Ghostty engine |
| [mariner](https://tunaos.org/docs/mariner) | A GNOME Files alternative — typeahead, dual-pane, Quick Look, full-text search |
| [Tavern](https://github.com/tuna-os/Tavern) | A GTK 4 front end for Homebrew on Linux |
| [mandelbrot](https://github.com/tuna-os/mandelbrot) | A GNOME-native Matrix client with calling, sliding sync and QR login |
| [bluefin-cli](https://github.com/tuna-os/bluefin-cli) | Shell and development-environment setup from the terminal |
| [compass](https://github.com/tuna-os/compass) | A fast, keyboard-first launcher for the Linux desktop, written in Rust |
| [quickcast](https://github.com/tuna-os/quickcast) | Quick GNOME screen recordings with microphone, webcam overlay and automatic file copying |
| [tuna-system](https://github.com/tuna-os/tuna-system) | Shows your TunaOS version, updates it, and goes back to the previous version |
| [tuna-remote](https://github.com/tuna-os/tuna-remote) | Remote desktop and remote support, with consent at every step |
| [agents](https://github.com/tuna-os/agents) | Chat with your AI agent in a native GTK 4 window |
| [gnome-extensions-store](https://github.com/tuna-os/gnome-extensions-store) | Find, install and update GNOME Shell extensions |
| [tuna-mail](https://github.com/tuna-os/tuna-mail) | Email for Android, based on Thunderbird, with Tuta and Proton accounts |

## Build and delivery

| Project | What it does |
|---|---|
| [tunaOS](https://github.com/tuna-os/tunaOS) | The image factory. Every published desktop image is built here |
| [tacklebox](https://github.com/tuna-os/tacklebox) | Turns bootc images into multi-desktop, deduplicated live ISOs and disk images |
| [iso-builder](https://github.com/tuna-os/iso-builder) | Tacklebox compiled to WebAssembly, so a browser can author an ISO with no build host |
| [corral](https://github.com/tuna-os/corral) | Boots every published image in a real VM and checks it reaches a desktop before promotion |
| [tunaos-packages](https://github.com/tuna-os/tunaos-packages) | The package factory: RPM and DEB repositories for what the bases do not ship |
| [remora](https://github.com/tuna-os/remora) | Local package layering that survives image updates |
| [installer](https://github.com/tuna-os/installer) | The native installers for bootc systems (GNOME, KDE, COSMIC, niri and XFCE), backed by the [fisherman](https://github.com/tuna-os/fisherman) service |
| [escape-hatch](https://github.com/tuna-os/escape-hatch) | Escape Hatch: move a Windows, macOS or Linux PC to TunaOS, or write a USB installer. It includes bootc-migrate, which converts a running bootc system in place, and Bootsahi, the Apple Silicon installer |
| [bootables](https://bootables.org) | A public catalog of signed bootc images |
| [branding](https://github.com/tuna-os/branding) | Species marks for installers, ISOs and docs |

Release plumbing ships alongside: [homebrew-tap](https://github.com/tuna-os/homebrew-tap) and [scoop-bucket](https://github.com/tuna-os/scoop-bucket) publish the tools for macOS and Windows, and [bst-ci](https://github.com/tuna-os/bst-ci) carries the shared workflows the image repos build on, with [changelog-action](https://github.com/tuna-os/changelog-action) diffing image package lists for release notes.

## Desktops built from source

| Project | What it is |
|---|---|
| [Tromsø](https://github.com/tuna-os/tromso) | KDE Plasma |
| [Brussels](https://github.com/tuna-os/brussels) | XFCE on Wayland |
| [Athens](https://github.com/tuna-os/athens) | Pantheon |
| [Ohio](https://github.com/tuna-os/ohio) | Bluefin Dakota with Tuna Desktop in place of GNOME Shell |
| [Tuna Desktop](https://github.com/tuna-os/tuna-desktop) | A reimplementation of GNOME Shell in Rust |

The images are built with [BuildStream](https://buildstream.build) on freedesktop-sdk, not assembled from prebuilt packages. GNOME OS and Project Bluefin's Dakota use the same approach.

## Services

[spindle](https://github.com/tuna-os/spindle) is a Matrix homeserver in one binary. It is a prerelease.

## Automation

[Hive](https://github.com/hivecommons/hive) coordinates AI agents across these repositories.
The TunaOS School and Reef hives run on Kubernetes in AWS with Talos Linux nodes.
[hive-lite](https://github.com/tuna-os/hive-lite) is a small version of the same pattern in one Go binary.
[gnome-hive-monitor](https://github.com/tuna-os/gnome-hive-monitor) shows hive status on the desktop, and
[ccleft](https://github.com/tuna-os/ccleft) shows how much agent quota is left.

## Documentation

| For | Go to |
|---|---|
| Installing and using TunaOS | [Introduction](https://tunaos.org/docs/intro) |
| One app or tool | [Project docs](https://tunaos.org/docs/project-docs) |
| Building and contributing | [Contribute](https://tunaos.org/docs/contribute) |

Most project pages are copied daily from each repository's README and `docs/` folder. To correct one, change it in that repository. [docs](https://github.com/tuna-os/docs) is the site itself.

## Forks

We maintain forks where our builds need them - [libcosmic](https://github.com/tuna-os/libcosmic), [iced](https://github.com/tuna-os/iced), [rust-atomicwrites](https://github.com/tuna-os/rust-atomicwrites), [rdocx](https://github.com/tuna-os/rdocx) - and send fixes upstream.

## Contributing

<!-- hive-contribute-plea: donated-compute appeal, keep in sync across repos -->
### Contribute compute — no code needed

**[Donate time with your AI CLI](https://hub.tunaos.org/#contribute).**

Your machine runs one task at a time using your signed-in AI coding CLI.
The relay alternates between eligible **School** (OS) and **Reef** (apps)
hives after each task. If one hive has no work, the other can continue.

The guide covers prerequisites, verified `just` setup, credentials, provider
costs, and how to stop with Ctrl+C. Your subscription quota or API charges apply.
Never post account credentials or API keys in issues or pull requests.

For code and documentation changes, follow the
[contribution guide](https://github.com/tuna-os/.github/blob/main/CONTRIBUTING.md)
or choose an [org-wide starter issue](https://github.com/issues?q=org%3Atuna-os+is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).
To fund the upstream projects TunaOS builds on, see [support](https://tunaos.org/support).

---

<div align="center">

[tunaos.org](https://tunaos.org) · [Docs](https://github.com/tuna-os/docs) · Built on Enterprise Linux

</div>
