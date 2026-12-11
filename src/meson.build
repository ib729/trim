install_subdir(
  'trim',
  install_dir: python.get_install_dir(),
  exclude_directories: ['__pycache__'],
)

configure_file(
  input: 'trim.in',
  output: 'trim',
  configuration: {'PYTHON': python.full_path()},
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)
