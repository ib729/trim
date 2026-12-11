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

meson.add_install_script('build-aux/meson/postinstall.py')
