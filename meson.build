project('trim',
  version: '0.1.0',
  meson_version: '>=0.63',
  license: 'MIT',
)

python = import('python').find_installation('python3')
gnome = import('gnome')
i18n = import('i18n')

subdir('data')
subdir('po')
subdir('src')

gnome.post_install(
  glib_compile_schemas: true,
  gtk_update_icon_cache: true,
)
