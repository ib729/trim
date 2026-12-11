#!/usr/bin/env python3

import os
import subprocess

prefix = os.environ.get("MESON_INSTALL_PREFIX", "/usr/local")
datadir = os.path.join(prefix, "share")

# Package managers set DESTDIR and run these steps themselves.
if not os.environ.get("DESTDIR"):
    print("Compiling gsettings schemas...")
    subprocess.run(
        ["glib-compile-schemas", "--strict", os.path.join(datadir, "glib-2.0", "schemas")],
        check=True,
    )
    print("Updating icon cache...")
    subprocess.run(
        ["gtk-update-icon-cache", "-qtf", os.path.join(datadir, "icons", "hicolor")],
        check=True,
    )
