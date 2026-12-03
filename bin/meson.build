bin_conf = configuration_data()
bin_conf.set('PYTHON', python.full_path())
configure_file(
  input: 'cardslicer.in',
  output: 'cardslicer',
  configuration: bin_conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)
