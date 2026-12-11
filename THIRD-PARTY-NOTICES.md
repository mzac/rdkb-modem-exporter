# Third-party notices

rdkb-modem-exporter is MIT licensed (see [LICENSE](LICENSE)). The web UI ships two pieces of
third-party work, both inside the Python package and the container image; nothing is loaded from a
network at run time.

## uPlot

* What: the chart library, `src/rdkb_modem_exporter/static/vendor/uPlot.iife.min.js` and
  `uPlot.min.css`, version 1.6.32, unmodified.
* Source: https://github.com/leeoniya/uPlot
* Licence: MIT, Copyright (c) Leon Sorokin. Full text:
  `src/rdkb_modem_exporter/static/vendor/LICENSE.uPlot`.

## Material Design Icons

* What: the SVG path data of 24 icons (for example `router-network`, `server-network`, `ethernet`,
  `lan`, `pulse`, `chart-line`, `database`), copied unmodified into
  `src/rdkb_modem_exporter/static/icons.js`. No icon font and no brand icons.
* Source: Material Design Icons by Pictogrammers, https://pictogrammers.com/library/mdi/,
  npm package `@mdi/svg` 7.4.47.
* Licence: Apache License 2.0 (the package's "Pictogrammers Free License" places the icons under
  Apache 2.0). Full text: `src/rdkb_modem_exporter/static/vendor/LICENSE.mdi`.
