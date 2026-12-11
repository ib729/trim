# Flatpak packaging

Maintainer notes for `com.ivanbelousov.trim.json`. The user-facing README lives at
the repository root.

## Build and run

```
flatpak install flathub org.gnome.Platform//48 org.gnome.Sdk//48
cd ..
flatpak-builder --user --install --force-clean build-flatpak flatpak/com.ivanbelousov.trim.json
flatpak run com.ivanbelousov.trim
```

The build needs `org.gnome.Platform//48` (408 MB download) and `org.gnome.Sdk//48`
(817 MB) from Flathub. Neither is installed on the development machine this was
written on, so no build has been run here. The manifest is checked with
`flatpak-builder --show-manifest`, which parses it the way the builder does, and
every path, module and command in it was checked against the project by hand.

## Modules

Two modules, so a pypdf bump does not rebuild the application:

1. `python3-pypdf` installs the sdist with `pip3` into `/app`, offline
   (`--no-index --find-links` on the fetched tarball), so the build never needs
   the network. The pin is `pypdf 7.3.1` with the sha256 published on PyPI.
2. `trim` builds the project with Meson. `command` is the `trim` launcher that
   Meson installs into `/app/bin`.

## Two details that matter

`glib-compile-schemas` runs in `post-install`, because a Flatpak build installs
with `DESTDIR` set and both `gnome.post_install()` and a custom install script
skip schema compilation in that case. Without this the app starts and then fails
to load its own settings.

The launcher in `src/trim.in` adds the prefix's `lib*/python*/site-packages` to
`sys.path` before importing the package. Meson installs the Python package under
the prefix, not into the runtime interpreter's own site-packages, so the plain
shebang alone would not find `trim` inside the sandbox.

`src/trim.in` is configured with the SDK's `python3`. The installed
`com.ivanbelousov.trim.desktop` already uses `Exec=trim` and
`Icon=com.ivanbelousov.trim`, so no `rename-desktop-file` or `rename-icon`
overrides are needed.

## Permissions

`--socket=wayland`, `--socket=fallback-x11`, `--share=ipc`, `--device=dri`,
`--filesystem=xdg-download` and `--env=GTK_USE_PORTAL=1`. File open and save go
through the portal; the downloads folder is granted because the exporter writes
the chosen file directly and remembers an export directory between runs, which a
document-portal path cannot promise.

## Before submitting to Flathub

- Replace the `dir` source of the `trim` module with a `git` source carrying the
  release `url`, `tag` and `commit`; `dir` is for local builds only.
- Add a real homepage to `data/com.ivanbelousov.trim.metainfo.xml`.
  `appstreamcli validate` currently reports `url-homepage-missing` as a warning
  and nothing else.
- Optionally add `x-checker-data` to the pypdf source so updates are proposed
  automatically.
