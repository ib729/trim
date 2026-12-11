# Flatpak packaging

Maintainer notes for `com.ivanbelousov.trim.json`. The user-facing README lives at
the repository root.

## Local build

From the repository root:

```
flatpak-builder --user --install --force-clean build-flatpak flatpak/com.ivanbelousov.trim.json
flatpak run com.ivanbelousov.trim
```

The build needs `org.gnome.Platform//48` and `org.gnome.Sdk//48` from Flathub
(`flatpak install flathub org.gnome.Platform//48 org.gnome.Sdk//48`).

## What was and was not checked

No Flatpak build was attempted while writing this manifest. Downloading the GNOME
SDK is roughly 1 GB from Flathub and requires explicit authorization on this
machine, so the manifest is only checked for valid JSON:

```
python3 -m json.tool flatpak/com.ivanbelousov.trim.json > /dev/null
```

The pypdf pin is verified: the sdist `pypdf-7.3.1.tar.gz` was downloaded from
PyPI and `sha256sum` gives `b4ff1c72c540a8491e7bab197e34eb4f21db5d92e4c962a66b1cf4abf336e234`,
which matches the digest published in PyPI's metadata.

## Architecture

Two independent modules, so bumping pypdf does not rebuild the application:

1. `python3-pypdf` fetches the sdist and installs it with `pip3` into `/app`,
   offline (`--no-index`, `--find-links` on the fetched file) so the build never
   reaches the network.
2. `trim` builds the project with Meson into `/app`; `trim` itself is then the
   `command` launcher.

`src/trim.in` is configured with the SDK's `python3`, and the installed
`com.ivanbelousov.trim.desktop` already uses `Exec=trim` and
`Icon=com.ivanbelousov.trim`, so no `rename-desktop-file` or `rename-icon`
overrides are needed.

## Before submitting to Flathub

- Replace the `dir` source of the `trim` module with a `git` source carrying the
  release `url` and `tag`; `dir` is for local builds only.
- Optionally add `x-checker-data` to the pypdf source so updates are proposed
  automatically.
