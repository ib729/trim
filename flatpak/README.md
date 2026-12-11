# Flatpak packaging

Maintainer notes for `com.ivanbelousov.trim.json`. The user-facing README lives at
the repository root.

## Build and run

```
flatpak install flathub org.gnome.Platform//51 org.gnome.Sdk//51
cd ..
flatpak-builder --user --install --force-clean --repo=build/repo --state-dir=build/state \
  build/flatpak flatpak/com.ivanbelousov.trim.json
flatpak run com.ivanbelousov.trim
```

This was built and installed on x86_64 with GNOME 51. The app starts and stays
running, `/app/share/glib-2.0/schemas` contains `gschemas.compiled`, and
`/app/lib/python3.14/site-packages/trim` is importable through the launcher.

Runtime 48 is end of life; Flathub wants the current stable branch, so the
manifest targets 51. Bumping `runtime-version` is the only change needed, but it
means downloading that branch.

## Modules

1. `poppler` builds `poppler-glib` with cmake-ninja, pinned to the
   `poppler-25.12.0` tag by commit. The GNOME runtime does not ship Poppler, and
   the preview renderer needs its GObject bindings.
   `ENABLE_BOOST=OFF` (no Boost headers in the SDK) and `ENABLE_GPGME=OFF`
   (`libgpgme` is in the SDK but absent from the runtime, so linking it would
   break the app at start). NSS, JPEG, TIFF, openjpeg2 and lcms2 are enabled
   because the runtime does carry them.
2. `python3-pypdf` installs the pure-Python wheel into `/app` offline
   (`--no-index --find-links`), so no build backend is needed and the build never
   reaches the network. The pin is `pypdf 7.3.1` with the sha256 published on
   PyPI.
3. `trim` builds the project with Meson; `command` is the `trim` launcher Meson
   installs into `/app/bin`.

## Three details that matter

`glib-compile-schemas` runs in `post-install`. A Flatpak build installs with
`DESTDIR` set, and both `gnome.post_install()` and a custom install script skip
schema compilation in that case. Without this the app starts and cannot load its
own settings.

The launcher in `src/trim.in` adds the prefix's `lib*/python*/site-packages` to
`sys.path` before importing the package, because Meson installs the Python
package under the prefix rather than into the runtime interpreter's own
site-packages.

`GI_TYPELIB_PATH` is already `/app/lib/girepository-1.0` inside the sandbox, so
Poppler's typelib is found without any `--env` entry; only the defaults for GTK,
libadwaita and Pango come from the runtime.

## Permissions

`--socket=wayland`, `--socket=fallback-x11`, `--share=ipc`, `--device=dri`,
`--filesystem=xdg-download` and `--env=GTK_USE_PORTAL=1`. File open and save go
through the portal; the downloads folder is granted because the exporter writes
the chosen file directly and remembers an export directory between runs, which a
document-portal path cannot promise.

## Tested and not tested here

Tested: the build succeeds end to end, the package installs, the app launches
inside the sandbox with and without a document argument, and the compiled schema
and Python package are where the launcher expects them.

Not tested: the print dialog inside the sandbox (no printer attached), and the
portal-based file chooser, which was only exercised on the host.

## Before submitting to Flathub

- Replace the `dir` source of the `trim` module with a `git` source carrying the
  release `url`, `tag` and `commit`; `dir` is for local builds only.
- Add a real homepage to `data/com.ivanbelousov.trim.metainfo.xml`.
  `appstreamcli validate` currently reports `url-homepage-missing` as a warning
  and nothing else.
- Optionally add `x-checker-data` to the pypdf and poppler sources so updates are
  proposed automatically.
