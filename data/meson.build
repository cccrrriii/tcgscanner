install_data(
  app_id + '.desktop',
  install_dir: get_option('datadir') / 'applications',
)

install_data(
  app_id + '.metainfo.xml',
  install_dir: get_option('datadir') / 'metainfo',
)

install_data(
  'icons/hicolor/scalable/apps' / app_id + '.svg',
  install_dir: get_option('datadir') / 'icons/hicolor/scalable/apps',
)

# PNG copies for menus and launchers that do not show SVG icons.
foreach size : ['48x48', '64x64', '128x128', '256x256', '512x512']
  install_data(
    'icons/hicolor' / size / 'apps' / app_id + '.png',
    install_dir: get_option('datadir') / 'icons/hicolor' / size / 'apps',
  )
endforeach

install_data(
  'icons/hicolor/symbolic/apps' / app_id + '-symbolic.svg',
  'icons/hicolor/symbolic/apps' / app_id + '-sell-symbolic.svg',  # the Sell tab
  install_dir: get_option('datadir') / 'icons/hicolor/symbolic/apps',
)

desktop_validate = find_program('desktop-file-validate', required: false)
if desktop_validate.found()
  test('validate-desktop', desktop_validate, args: [files(app_id + '.desktop')])
endif

appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
  test('validate-metainfo', appstreamcli,
    args: ['validate', '--no-net', '--explain', files(app_id + '.metainfo.xml')])
endif
